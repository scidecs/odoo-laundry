# -*- coding: utf-8 -*-
{
    "name": "Laundry & Dry Cleaning",
    "summary": "Counter orders, barcode tags, plant stages, delivery and billing",
    "description": """
Laundry & Dry Cleaning
======================
A counter screen, barcode tags for every piece, stages in the plant, machine loads, transfer sheets between shops, pickup and
delivery, packages, monthly invoices and staff pay for laundries and dry cleaners. Free, for Odoo 17, 18, 19 and 20,
Community and Enterprise.
""",
    "version": "18.0.1.0.0",
    "category": "Services",
    "author": "Scidecs",
    "maintainer": "Scidecs",
    "website": "https://www.scidecs.com/contact?source=odoo-store-laundry",
    "support": "hello@scidecs.com",
    "license": "LGPL-3",
    "depends": ["base", "web", "mail", "product", "account", "stock"],
    "data": [
        "security/laundry_groups.xml",
        "security/ir.model.access.csv",
        "security/ir_rule_data.xml",
        "data/laundry_data.xml",
        "report/laundry_reports.xml",
        "views/laundry_wizard_views.xml",
        "views/laundry_setup_views.xml",
        "views/laundry_staff_views.xml",
        "views/laundry_customer_views.xml",
        "views/laundry_order_views.xml",
        "views/laundry_plant_views.xml",
        "views/laundry_stop_views.xml",
        "views/laundry_offer_views.xml",
        "views/menus.xml",
        "data/scidecs_usage_data.xml",
        "data/laundry_setup.xml",
    ],
    "demo": ["demo/laundry_demo.xml"],
    "assets": {
        "web.assets_backend": [
            "scidecs_laundry/static/src/counter/counter.scss",
            "scidecs_laundry/static/src/counter/counter.js",
            "scidecs_laundry/static/src/counter/counter.xml",
            "scidecs_laundry/static/src/scan/scan.scss",
            "scidecs_laundry/static/src/scan/scan.js",
            "scidecs_laundry/static/src/scan/scan.xml",
        ],
    },
    "images": ["static/description/cover.png"],
    "application": True,
    "installable": True,
    "auto_install": False,
}
