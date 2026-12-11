========================
sale_stock_picking_merge
========================

Glue between ``sale_stock`` and ``stock_picking_merge``.

A picking's ``sale_id`` only holds one sale order, so once pickings from
different orders are merged the result drops off the delivery smart button of
every order but one. This adds those pickings back (count and action) by
following the order lines' stock moves.
