"""
Glodo Cloud Client Controllers.

These endpoints are called by the Glodo Cloud server to manage this
Odoo instance. Most endpoints require AES-GCM authentication using
the shared secret established during enrollment.
"""

import logging
import time
from contextlib import contextmanager

import psycopg2
from werkzeug.exceptions import BadRequest, Forbidden, HTTPException, NotFound

from odoo import SUPERUSER_ID, api, release
from odoo.http import Controller, request, route
from odoo.modules.db import list_dbs
from odoo.modules.registry import Registry

from ..utils.cloc import CustomCloc
from ..utils.crypto import get_client_config, glodo_authenticated

_logger = logging.getLogger(__name__)


@contextmanager
def db_env(db_name, action):
    """
    Superuser environment on ``db_name``, committed on exit.

    Endpoints are server-wide, so the database is not the one (if any) of the
    request. Unexpected errors are reported as "Failed to <action>".
    """
    try:
        with Registry(db_name).cursor() as cr:
            yield api.Environment(cr, SUPERUSER_ID, {})
    except HTTPException:
        raise
    except Exception as e:
        _logger.error("Failed to %s in %s: %s", action, db_name, e)
        raise BadRequest(f"Failed to {action}: {e}") from e


def get_payload_database():
    db_name = request.glodo_payload.get("database")
    if not db_name:
        raise BadRequest("Missing 'database' in request payload")
    return db_name


def get_payload_user_id():
    user_id = request.glodo_payload.get("user_id")
    if not user_id:
        raise BadRequest("Missing 'user_id' in request payload")
    try:
        return int(user_id)
    except (TypeError, ValueError) as e:
        raise BadRequest("Invalid user_id format") from e


class GlodoCloudClient(Controller):
    """
    Controller endpoints for Glodo Cloud client functionality.

    Endpoints are server-wide (not database-specific) and use
    AES-GCM encryption for authentication.
    """

    @route(
        "/glodo_cloud/ping",
        type="http",
        auth="none",
        methods=["GET"],
        csrf=False,
    )
    def ping(self, **kwargs):
        """Simple health check endpoint (unauthenticated)."""
        instance_id, _secret = get_client_config()
        return request.make_json_response(
            {
                "status": "ok",
                "timestamp": int(time.time()),
                "enrolled": instance_id is not None,
            }
        )

    @route(
        "/glodo_cloud/info",
        type="http",
        auth="none",
        methods=["POST"],
        csrf=False,
    )
    @glodo_authenticated
    def info(self, **kwargs):
        """
        Return instance information including all compatible databases.

        Response includes:
        - Instance-level information (Odoo version, etc.)
        - List of databases with module info and CLOC breakdown
        """
        try:
            all_dbs = list_dbs(force=True)
        except psycopg2.Error as e:
            _logger.warning("Could not list databases: %s", e)
            all_dbs = []

        databases = [self._get_database_info(db_name) for db_name in all_dbs]
        return request.make_json_response(
            {
                "instance": {
                    "odoo_version": release.version,
                    "server_version_info": list(release.version_info),
                },
                "databases": [info for info in databases if info],
            }
        )

    def _get_database_info(self, db_name: str) -> dict | None:
        """Gather information about a database, None if it is not accessible."""
        try:
            with db_env(db_name, "get info") as env:
                ICP = env["ir.config_parameter"]
                modules = env["ir.module.module"].search([("state", "=", "installed")])
                return {
                    "name": db_name,
                    "user_count": env["res.users"].search_count(
                        [("share", "=", False)]
                    ),
                    # Enterprise subscription metadata, when present.
                    "expiration_date": ICP.get_str("database.expiration_date") or None,
                    "expiration_reason": ICP.get_str("database.expiration_reason")
                    or None,
                    "installed_modules": [
                        {"name": m.name, "version": m.installed_version or ""}
                        for m in modules
                    ],
                    "cloc": self._get_cloc(env),
                }
        except BadRequest:
            # Already logged, skip the database
            return None

    def _get_cloc(self, env) -> dict:
        try:
            cloc = CustomCloc()
            cloc.count_env(env)
            return cloc.summary()
        # A CLOC failure must not hide the rest of the database info
        except Exception as e:  # noqa: BLE001
            _logger.warning("CLOC failed for %s: %s", env.cr.dbname, e)
            return {"error": str(e)}

    @route(
        "/glodo_cloud/users",
        type="http",
        auth="none",
        methods=["POST"],
        csrf=False,
    )
    @glodo_authenticated
    def users(self, **kwargs):
        """
        Return users for a specific database.

        Payload: {"database": "db_name"}
        """
        db_name = get_payload_database()

        with db_env(db_name, "get users") as env:
            users = (
                env["res.users"]
                .with_context(active_test=False)
                .search([("share", "=", False)])
            )
            user_list = [
                {
                    "id": user.id,
                    "login": user.login,
                    "name": user.name,
                    "email": user.email or None,
                    "active": user.active,
                    "share": user.share,
                    "last_login": user.login_date.isoformat(sep=" ", timespec="seconds")
                    if user.login_date
                    else None,
                }
                for user in users
            ]

        return request.make_json_response({"database": db_name, "users": user_list})

    @route(
        "/glodo_cloud/become",
        type="http",
        auth="none",
        methods=["POST"],
        csrf=False,
    )
    @glodo_authenticated
    def become(self, **kwargs):
        """
        Become a user on a specific database.

        Payload: {"database": "db_name", "user_id": 5}

        Creates a session for the specified user and redirects to /odoo.
        """
        db_name = get_payload_database()
        user_id = get_payload_user_id()

        with db_env(db_name, "validate user") as env:
            user = env["res.users"].browse(user_id)
            if not user.exists():
                raise NotFound(f"User {user_id} not found")
            if not user.active:
                raise Forbidden("Cannot become an inactive user")
            if user.share:
                raise Forbidden("Cannot become a portal/public user")

            login = user.login
            session_token = user._compute_session_token(request.session.sid)

        # Not odoo.http.session.finalize(): it rotates the session, which needs
        # request.env, and that is missing when the request has no database.
        request.session.update(
            db=db_name,
            uid=user_id,
            login=login,
            session_token=session_token,
        )

        _logger.info(
            "Glodo Cloud: Become user %s (ID: %d) in database %s",
            login,
            user_id,
            db_name,
        )

        return request.redirect("/odoo")

    @route(
        "/glodo_cloud/user_manage",
        type="http",
        auth="none",
        methods=["POST"],
        csrf=False,
    )
    @glodo_authenticated
    def user_manage(self, **kwargs):
        """
        Archive or unarchive a user on a specific database.

        Payload: {"database": "db_name", "user_id": 5, "action": "archive|unarchive"}
        """
        db_name = get_payload_database()
        user_id = get_payload_user_id()
        action = request.glodo_payload.get("action")
        if action not in ("archive", "unarchive"):
            raise BadRequest("Invalid action. Must be 'archive' or 'unarchive'")
        if user_id == SUPERUSER_ID:
            raise Forbidden("Cannot modify system/admin users")

        active = action == "unarchive"
        with db_env(db_name, f"{action} user") as env:
            user = env["res.users"].browse(user_id)
            if not user.exists():
                raise NotFound(f"User {user_id} not found")
            user.active = active
            login = user.login

        _logger.info(
            "Glodo Cloud: User %s (ID: %d) %sd in database %s",
            login,
            user_id,
            action,
            db_name,
        )

        return request.make_json_response(
            {
                "success": True,
                "database": db_name,
                "user_id": user_id,
                "active": active,
            }
        )
