"""Sample repositories for the M3 tests (local git only; nothing leaves the machine)."""

from __future__ import annotations

from pathlib import Path

from conftest import make_config, sh

BACKEND = {
    "src/shop/__init__.py": "",
    "src/shop/db.py": (
        "def connect():\n    return None\n\n\n"
        "def fetch_orders(conn, user_id):\n"
        "    return conn.execute('SELECT id, total FROM orders WHERE user_id = ?', (user_id,))\n"
    ),
    "src/shop/pricing.py": (
        "# Implements BR-1: orders over 100 get a 10% discount.\n"
        "def discount(total):\n    return total * 0.9 if total > 100 else total\n\n\n"
        "def order_total(items):\n    return discount(sum(items))\n"
    ),
    "src/shop/api.py": (
        "from shop.db import connect, fetch_orders\nfrom shop.pricing import order_total\n\n\n"
        "class Base:\n    pass\n\n\nclass OrderView(Base):\n    pass\n\n\n"
        "@app.get('/api/orders/{user_id}')\n"
        "def list_orders(user_id):\n    return fetch_orders(connect(), user_id)\n\n\n"
        "@app.post('/api/checkout')\n"
        "def checkout(items):\n    return order_total(items)\n"
    ),
    "migrations/001_init.sql": (
        "CREATE TABLE orders (\n  id INTEGER PRIMARY KEY,\n  user_id INTEGER,\n  total REAL\n);\n"
    ),
    "tests/test_pricing.py": (
        "from shop.pricing import discount, order_total\n\n\n"
        "def test_discount_br_1():\n    # BR-1\n    assert discount(200) == 180\n\n\n"
        "def test_total():\n    assert order_total([1, 2]) == 3\n"
    ),
    "docs/requirements.md": (
        "# Requirements\n\nREQ-1 Customers can list orders.\n\nBR-1 Orders over 100 get a discount; see `discount`.\n"
    ),
    "config/settings.toml": "[database]\nurl = 'sqlite://'\n\n[pricing]\nthreshold = 100\n",
    ".env": "API_KEY=abc\n",
}

MOBILE = {
    "app/orders.ts": (
        "import { http } from './http';\n"
        "export async function loadOrders(id: string) {\n"
        "  return fetch(`https://api.example.com/api/orders/${id}`);\n}\n"
    ),
    "app/http.ts": "export const http = {};\n",
    "app/orders.test.ts": "import { loadOrders } from './orders';\ntest('x', () => loadOrders('1'));\n",
}

ADMIN = {
    "web/checkout.js": "export function pay(items) {\n  return axios.post('/api/checkout', items);\n}\n",
}

OPS = {
    "ops/report.py": "def nightly():\n    return 'no http use'\n",
}


def write_repo(root: Path, files: dict, message: str = "init") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    if not (root / ".git").exists():
        sh(root, "git", "init", "-q", "-b", "main")
        sh(root, "git", "config", "user.email", "t@example.com")
        sh(root, "git", "config", "user.name", "t")
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (root / ".gitignore").write_text(".agentforge/\n")
    sh(root, "git", "add", "-A")
    sh(root, "git", "commit", "-q", "-m", message)
    return root


def backend(tmp_path: Path, extra_toml: str = ""):
    root = write_repo(tmp_path / "backend", BACKEND, "init: fix #7 order totals")
    cfg, ledger = make_config(root, extra_toml)
    return root, cfg, ledger


def workspace(tmp_path: Path):
    """A parent folder with four repositories listed under [repos.*]."""
    ws = tmp_path / "ws"
    ws.mkdir(parents=True)
    write_repo(ws / "backend", BACKEND)
    write_repo(ws / "mobile", MOBILE)
    write_repo(ws / "admin", ADMIN)
    write_repo(ws / "ops", OPS)
    extra = "".join(f'\n[repos.{n}]\npath = "{n}"\n' for n in ("backend", "mobile", "admin", "ops"))
    extra += '\n[project]\nname = "shop"\n'
    cfg, ledger = make_config(ws, extra)
    return ws, cfg, ledger
