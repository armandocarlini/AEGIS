"""Production incident scenarios: bugs that appear while the system is running, without any deploy."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from src.demo_api import add_orders, build_db, load_service, run_window, window_features

ROOT = Path(__file__).resolve().parents[2]
VERSION = "2.4.0"

SCENARIOS = {
    "growth": {
        "title": "Crescimento do uso",
        "trigger": "Começar uma promoção (muitos pedidos novos)",
        "story": "Uma promoção traz muitos pedidos. O resumo de pedidos do dia fica cada vez mais lento.",
    },
    "gift": {
        "title": "Dado inesperado de um cliente",
        "trigger": "Um cliente faz um pedido com brinde",
        "story": "Um cliente faz um pedido com um brinde, item que não tem preço. O resumo passa a dar erro.",
    },
    "dblock": {
        "title": "Banco de dados instável",
        "trigger": "Uma rotina de backup trava o banco",
        "story": "Uma rotina de backup trava o banco de dados por instantes. Parte dos acessos começa a falhar.",
    },
}


def base_file(scenario: str) -> Path:
    return ROOT / "src" / "scenarios" / scenario / "orders_service.py"


class Production:
    """The running store: database + traffic. Incidents are triggered by events, not by deploys."""

    def __init__(self, scenario: str, seed: int = 2026, cost_mode: str = "spin", start_orders: int = 2):
        assert scenario in SCENARIOS, scenario
        self.scenario, self.cost_mode = scenario, cost_mode
        self.rng = np.random.default_rng(seed)
        self.conn = build_db(n_orders=start_orders, seed=7)
        self.triggered, self.growth, self.fail_rate = False, 0, 0.0

    def trigger(self) -> str:
        """The production event that exposes the latent bug."""
        self.triggered = True
        if self.scenario == "growth":
            self.growth = 4  # new orders per 10 s window during the promotion
        elif self.scenario == "gift":
            add_orders(self.conn, 0, self.rng, gift=True)
        elif self.scenario == "dblock":
            self.fail_rate = 0.12  # 12% of queries hit "database is locked" while the backup runs
        return SCENARIOS[self.scenario]["story"]

    def serve_window(self, service_path, window: int, version: str) -> tuple[dict, list[dict]]:
        if self.growth:
            add_orders(self.conn, self.growth, self.rng)
        logs = run_window(load_service(Path(service_path)), self.conn, self.rng, window, version,
                          self.cost_mode, self.fail_rate)
        return window_features(logs), logs

    def orders(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
