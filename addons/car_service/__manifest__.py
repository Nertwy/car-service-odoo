{
    "name": "Car Service",
    "version": "18.0.1.0.0",
    "summary": "Service orders, CRM leads and maintenance reminders",
    "author": "Nertwy",
    "license": "LGPL-3",
    "category": "Services",
    "depends": ["crm", "mail"],
    "data": [
        "security/car_service_security.xml",
        "security/ir.model.access.csv",
        "data/ir_sequence_data.xml",
        "views/car_vehicle_views.xml",
        "views/car_service_order_views.xml",
        "views/car_service_menus.xml",
    ],
    "application": True,
    "installable": True,
}
