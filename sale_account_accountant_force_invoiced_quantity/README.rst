sale_account_accountant_force_invoiced_quantity
===============================================

Glue between ``sale_account_accountant`` and ``sale_force_invoiced_quantity``.

The Invoices To Be Issued and Invoiced Not Delivered reports, and the accrued
revenue entry wizard, compare what an order line has delivered with what its
invoices cover. A quantity marked ``force_invoiced_quantity`` was invoiced
outside Odoo, so no invoice of the order ever covers it and the line would be
listed, and accrued, for good.

This module counts the forced quantity as invoiced at any date, and leaves
lines forced in full out of the reports altogether.

Only the line's ``force_invoiced_quantity`` is used, not the order's
``force_invoiced`` flag: lines added to a force invoiced order afterwards still
need invoicing.
