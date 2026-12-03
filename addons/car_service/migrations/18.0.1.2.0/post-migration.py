from typing import Any


def migrate(cr: Any, version: str) -> None:
    """Move the free-text brand of vehicles into car.brand records.

    Names are matched ignoring case and surrounding spaces, so seeded brands are reused and
    only unknown ones are created. Odoo drops the old text column after this script runs.

    Args:
        cr: database cursor
        version: previously installed module version
    """
    cr.execute("SELECT 1 FROM information_schema.columns WHERE table_name = 'car_vehicle' AND column_name = 'brand'")
    if not cr.fetchone():
        return

    cr.execute(
        """
        INSERT INTO car_brand (name, create_date, write_date)
        SELECT MIN(btrim(brand)), now(), now()
          FROM car_vehicle
         WHERE btrim(coalesce(brand, '')) <> ''
         GROUP BY lower(btrim(brand))
        ON CONFLICT (lower(name)) DO NOTHING
        """
    )

    cr.execute(
        """
        UPDATE car_vehicle v
           SET brand_id = b.id
          FROM car_brand b
         WHERE lower(b.name) = lower(btrim(v.brand))
           AND v.brand_id IS NULL
        """
    )
