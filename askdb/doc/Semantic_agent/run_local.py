import argparse
import asyncio
import sqlite3
from pathlib import Path

from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from semantic_agent.agent import root_agent

APP_NAME = "semantic_layer_app"
USER_ID = "local_user"
SESSION_ID = "semantic_session_1"


def create_sample_sqlite(db_path: str = "./sample_store.db") -> str:
    """Creates a small sample SQLite database so you can test immediately."""
    if Path(db_path).exists():
        Path(db_path).unlink()
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.executescript(
        """
        CREATE TABLE customers (
            customer_id INTEGER PRIMARY KEY,
            customer_name TEXT NOT NULL,
            segment TEXT,
            country TEXT
        );
        CREATE TABLE products (
            product_id INTEGER PRIMARY KEY,
            product_name TEXT NOT NULL,
            category TEXT,
            unit_price REAL NOT NULL
        );
        CREATE TABLE orders (
            order_id INTEGER PRIMARY KEY,
            customer_id INTEGER,
            product_id INTEGER,
            order_date TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            discount_pct REAL DEFAULT 0.0,
            total_amount REAL NOT NULL,
            FOREIGN KEY (customer_id) REFERENCES customers(customer_id),
            FOREIGN KEY (product_id) REFERENCES products(product_id)
        );
        INSERT INTO customers VALUES
            (1, 'Acme Corp', 'Enterprise', 'India'),
            (2, 'Nova Retail', 'SMB', 'India'),
            (3, 'BlueSky Co', 'Mid-Market', 'USA');
        INSERT INTO products VALUES
            (10, 'Cloud Sync Pro', 'Software', 499.0),
            (11, 'Edge Gateway', 'Hardware', 250.0);
        INSERT INTO orders VALUES
            (1001, 1, 10, '2026-10-01', 2, 0.10, 898.2),
            (1002, 2, 11, '2026-10-03', 4, 0.00, 1000.0),
            (1003, 1, 11, '2026-11-12', 1, 0.05, 237.5);
        """
    )
    conn.commit()
    conn.close()
    return f"sqlite:///{Path(db_path).resolve()}"


async def run_pipeline(source: str, output_dir: str):
    session_service = InMemorySessionService()
    await session_service.create_session(
        app_name=APP_NAME,
        user_id=USER_ID,
        session_id=SESSION_ID,
    )

    runner = Runner(
        app_name=APP_NAME,
        agent=root_agent,
        session_service=session_service,
    )

    prompt = (
        f"Build a complete semantic layer strictly from this data source:\n"
        f"source: {source}\n"
        f"output_dir: {output_dir}"
    )
    message = types.Content(role="user", parts=[types.Part(text=prompt)])

    async for event in runner.run_async(
        user_id=USER_ID,
        session_id=SESSION_ID,
        new_message=message,
    ):
        if event.author and event.content and event.content.parts:
            for part in event.content.parts:
                if part.text:
                    print(f"\n[{event.author}]\n{part.text}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", help="Path to CSV file/folder or SQLAlchemy DB URL")
    parser.add_argument("--output", default="./output", help="Output directory")
    args = parser.parse_args()

    target_source = args.source or create_sample_sqlite()
    print(f"Running ADK Semantic Layer Pipeline on: {target_source}")
    asyncio.run(run_pipeline(target_source, args.output))
