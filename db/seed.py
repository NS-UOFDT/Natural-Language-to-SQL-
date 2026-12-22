import os
import random
import importlib
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

psycopg = importlib.import_module("psycopg")

DB_URL = os.getenv(
    "ADMIN_DATABASE_URL",
    "postgresql://postgres:postgres@localhost:5432/analytics_db",
)

RNG = random.Random(42)

FIRST_NAMES = [
    "Aarav", "Priya", "Liam", "Sofia", "Noah", "Maya", "Ethan", "Elena",
    "Arjun", "Chloe", "Lucas", "Ananya", "Mateo", "Hannah", "Omar", "Zoe",
    "Rohan", "Clara", "Kenji", "Nadia",
]
LAST_NAMES = [
    "Sharma", "Patel", "Nair", "Miller", "Garcia", "Kim", "Chen", "Smith",
    "Silva", "Brooks", "Reddy", "Hayes", "Tanaka", "Rossi", "Khan", "Lopez",
]
SEGMENTS = ["Enterprise", "Mid-Market", "SMB"]
SEGMENT_WEIGHTS = [0.20, 0.35, 0.45]

REGIONS = ["North America", "EMEA", "APAC", "LATAM"]
REGION_WEIGHTS = [0.40, 0.25, 0.25, 0.10]

PRODUCTS = [
    ("CLD-101", "Core Cloud Compute", "Cloud", "45.00", "120.00"),
    ("CLD-102", "Edge Storage Node", "Cloud", "30.00", "85.00"),
    ("CLD-103", "Managed Postgres Cluster", "Cloud", "70.00", "195.00"),
    ("ANL-201", "BI Dashboard Suite", "Analytics", "25.00", "90.00"),
    ("ANL-202", "Real-Time Event Pipeline", "Analytics", "60.00", "180.00"),
    ("ANL-203", "Forecasting Engine", "Analytics", "55.00", "160.00"),
    ("SEC-301", "Zero-Trust Gateway", "Security", "40.00", "135.00"),
    ("SEC-302", "Audit Log Vault", "Security", "20.00", "75.00"),
    ("SEC-303", "Secrets Manager Pro", "Security", "18.00", "65.00"),
    ("ADD-401", "Priority Support Pack", "Add-ons", "15.00", "50.00"),
    ("ADD-402", "SSO Connector", "Add-ons", "10.00", "40.00"),
    ("ADD-403", "Dedicated Onboarding", "Add-ons", "120.00", "350.00"),
]

ORDER_STATUSES = ["completed", "refunded", "cancelled"]
STATUS_WEIGHTS = [0.82, 0.10, 0.08]
DISCOUNTS = [Decimal("0.00"), Decimal("0.00"), Decimal("5.00"), Decimal("10.00"), Decimal("15.00"), Decimal("20.00")]


def random_date(start: date, end: date) -> date:
    delta_days = (end - start).days
    return start + timedelta(days=RNG.randint(0, max(delta_days, 0)))


def money(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def seed() -> None:
    signup_start = date(2024, 6, 1)
    signup_end = date(2026, 10, 31)
    order_window_start = date(2025, 1, 1)
    order_window_end = date(2026, 12, 15)

    # 1. Generate 200 customers
    customers = []
    for i in range(1, 201):
        first = RNG.choice(FIRST_NAMES)
        last = RNG.choice(LAST_NAMES)
        full_name = f"{first} {last}"
        email = f"{first.lower()}.{last.lower()}.{i}@example.com"
        segment = RNG.choices(SEGMENTS, weights=SEGMENT_WEIGHTS, k=1)[0]
        region = RNG.choices(REGIONS, weights=REGION_WEIGHTS, k=1)[0]
        signup_date = random_date(signup_start, signup_end)
        customers.append((full_name, email, segment, region, signup_date))

    with psycopg.connect(DB_URL) as conn:
        with conn.cursor() as cur:
            # Make script repeatable with identical IDs
            cur.execute(
                "TRUNCATE TABLE order_items, orders, products, customers RESTART IDENTITY CASCADE;"
            )

            cur.executemany(
                """
                INSERT INTO customers (full_name, email, segment, region, signup_date)
                VALUES (%s, %s, %s, %s, %s);
                """,
                customers,
            )

            cur.executemany(
                """
                INSERT INTO products (sku, product_name, category, unit_cost, list_price)
                VALUES (%s, %s, %s, %s, %s);
                """,
                PRODUCTS,
            )

            cur.execute("SELECT customer_id, signup_date FROM customers ORDER BY customer_id;")
            db_customers = cur.fetchall()

            cur.execute("SELECT product_id, list_price FROM products ORDER BY product_id;")
            db_products = cur.fetchall()

            # 2. Generate 2,500 orders (total_amount populated right after order_items)
            orders = []
            for _ in range(2500):
                customer_id, signup_dt = RNG.choice(db_customers)
                earliest = max(order_window_start, signup_dt)
                order_dt = random_date(earliest, order_window_end)
                status = RNG.choices(ORDER_STATUSES, weights=STATUS_WEIGHTS, k=1)[0]
                orders.append((customer_id, order_dt, status, Decimal("0.00")))

            cur.executemany(
                """
                INSERT INTO orders (customer_id, order_date, status, total_amount)
                VALUES (%s, %s, %s, %s);
                """,
                orders,
            )

            cur.execute("SELECT order_id FROM orders ORDER BY order_id;")
            order_ids = [row[0] for row in cur.fetchall()]

            # 3. Generate 1-4 unique line items per order & compute exact order totals
            order_items = []
            order_totals = []
            for oid in order_ids:
                chosen_products = RNG.sample(db_products, k=RNG.randint(1, 4))
                running_total = Decimal("0.00")
                for pid, list_price in chosen_products:
                    qty = RNG.randint(1, 10)
                    discount_pct = RNG.choice(DISCOUNTS)
                    multiplier = Decimal("1.00") - (discount_pct / Decimal("100.00"))
                    line_total = money(Decimal(qty) * list_price * multiplier)
                    running_total += line_total
                    order_items.append((oid, pid, qty, list_price, discount_pct))
                order_totals.append((money(running_total), oid))

            cur.executemany(
                """
                INSERT INTO order_items (order_id, product_id, quantity, unit_price, discount_pct)
                VALUES (%s, %s, %s, %s, %s);
                """,
                order_items,
            )

            cur.executemany(
                "UPDATE orders SET total_amount = %s WHERE order_id = %s;",
                order_totals,
            )

            # Quick row count check
            for tbl in ("customers", "products", "orders", "order_items"):
                cur.execute(f"SELECT COUNT(*) FROM {tbl};")
                print(f"{tbl}: {cur.fetchone()[0]} rows")


if __name__ == "__main__":
    seed()