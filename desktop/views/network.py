"""
Network Map: who is linked to which stocks, from exchange and SEBI disclosures (NIRIKSHAK_JKL_SPEC J5). It shows stocks,
disclosures and dates, never a profile of a person.
"""
from __future__ import annotations

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QComboBox, QDateEdit, QGraphicsEllipseItem, QGraphicsItem, QGraphicsLineItem, QGraphicsScene, QGraphicsSimpleTextItem,
    QGraphicsView, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy,
)

from app.nirikshak_ai.network import DISCLAIMER
from desktop import theme
from desktop.views.base import BaseView
from desktop.widgets.common import Banner, make_table, pen
from desktop.widgets.components import InfoBanner, titled_card
from desktop.workers import with_session

LINK_TYPES = {"": "All links", "traded_in": "Bulk / block / SAST deals", "counterparty_same_day": "Opposite sides, same day",
              "co_holder": "Holders of 1% or more", "promoter_of": "Promoters", "named_together_in_sebi_order": "SEBI orders",
              "huf_of": "HUF of the same name", "trust_of": "Trust of the same name", "llp_of": "LLP of the same name",
              "company_of": "Company of the same name", "fund_of": "Fund of the same name", "same_name_as": "Same name, other legal form"}
CLUSTER_COLUMNS = [("score", "Score (0–1)", "float3"), ("reason", "Stands out for", "text"),
                   ("members", "Entities", "int"), ("everyday", "of them everyday traders", "int"), ("stocks_text", "Shared stocks", "text"),
                   ("last_day", "Last activity", "text")]
REVIEW_COLUMNS = [("name_a", "Name", "text"), ("name_b", "Possibly the same", "text"), ("similarity", "Similarity", "float3")]
MERGE_COLUMNS = [("kept", "Name", "text"), ("merged", "Merged with", "text"), ("by", "By", "text"), ("when", "When (UTC)", "text")]


def _ns():
    from app.services import network_service
    return network_service


def _platform():
    from app.platform.profile import get_platform
    return get_platform()


def _overview(db) -> dict:
    ns = _ns()
    return {"clusters": ns.top_clusters(db), "reviews": ns.reviews(db), "merges": ns.merges(db)[:500], "stats": ns.stats(db)}


class _Node(QGraphicsEllipseItem):
    def __init__(self, view, node: str, info: dict, x: float, y: float):
        r = 9 if node.startswith("E:") else 12
        super().__init__(-r, -r, 2 * r, 2 * r)
        self.view, self.node = view, node
        token = "accent.teal" if node.startswith("E:") else "info.blue" if node.startswith("S:") else "sev.critical"
        self.setPen(pen(token, 2))
        if not info["everyday"]:
            self.setBrush(theme.color(token))
        self.setPos(x, y)
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(info["label"] + (" (everyday trader)" if info["everyday"] else "") + " — click to add its links")
        text = QGraphicsSimpleTextItem(info["label"][:32], self)
        text.setBrush(theme.color("text.primary"))
        text.setPos(r + 4, -8)

    def mousePressEvent(self, event):
        self.view.expand(self.node)


class _Link(QGraphicsLineItem):
    def __init__(self, view, link: dict, a, b):
        super().__init__(*a, *b)
        self.view, self.link = view, link
        strong = link["type"] == "named_together_in_sebi_order"
        p = pen("sev.critical" if strong else "text.secondary", 3 if strong else 1.5)
        p.setCosmetic(True)
        self.setPen(p)
        self.setToolTip(f"{LINK_TYPES[link['type']]} · {link['day']}")
        self.setCursor(Qt.PointingHandCursor)

    def mousePressEvent(self, event):
        self.view.show_link(self.link)


class NetworkView(BaseView):
    key = "network"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.graph: dict = {"nodes": {}, "links": []}
        self.find = QLineEdit()
        self.find.setPlaceholderText("Stock symbol or disclosed name")
        self.find.returnPressed.connect(self.search)
        show = QPushButton("Show")
        show.setObjectName("primary")
        show.clicked.connect(self.search)
        self.type = QComboBox()
        for key, text in LINK_TYPES.items():
            self.type.addItem(text, key)
        self.since, self.until = QDateEdit(QDate.currentDate().addYears(-1)), QDateEdit(QDate.currentDate())
        self.rebuild_btn = QPushButton("Rebuild network")
        self.rebuild_btn.setToolTip("Reads every stored disclosure again. Not possible during market hours (09:00–15:45 IST).")
        self.rebuild_btn.clicked.connect(self.rebuild)
        bar = QHBoxLayout()
        bar.addWidget(self.find, 1)
        for w in (show, self.type, QLabel("from"), self.since, QLabel("to"), self.until, self.rebuild_btn):
            bar.addWidget(w)
        for d in (self.since, self.until):
            d.setCalendarPopup(True)
        self.scene = QGraphicsScene(self)
        self.canvas = QGraphicsView(self.scene)
        self.canvas.setRenderHint(QPainter.Antialiasing)
        self.canvas.setMinimumHeight(420)
        self.canvas.setAccessibleName("Map of disclosed links between entities and stocks")
        self.detail = QLabel("Search a stock, or select a cluster. Click a dot to add its links; click a line for its source document.")
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.detail.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.summary = QLabel("")
        self.summary.setObjectName("muted")
        self.clusters, self.c_model, self.c_proxy = make_table(CLUSTER_COLUMNS, empty_text="No clusters yet. They build up from the daily disclosures.")
        self.clusters.selectionModel().selectionChanged.connect(lambda *_: self.show_cluster())
        self.review, self.r_model, self.r_proxy = make_table(REVIEW_COLUMNS, empty_text="No similar names to check.")
        self.merged, self.m_model, self.m_proxy = make_table(MERGE_COLUMNS, empty_text="No merged names.")
        same, apart, undo = QPushButton("Same entity"), QPushButton("Keep separate"), QPushButton("Undo merge")
        same.clicked.connect(lambda: self.decide(True))
        apart.clicked.connect(lambda: self.decide(False))
        undo.clicked.connect(self.undo)
        buttons = QHBoxLayout()
        for b in (same, apart, undo):
            buttons.addWidget(b)
        buttons.addStretch(1)
        self.tables = [("Clusters", self.clusters), ("Similar names", self.review), ("Merged names", self.merged)]
        lay = self.page()
        lay.addWidget(Banner(DISCLAIMER, "warn"))
        lay.addLayout(bar)
        lay.addWidget(self.canvas, 3)
        lay.addWidget(self.detail)
        lay.addWidget(titled_card("Clusters of connected entities", self.clusters))
        lay.addWidget(self.summary)
        lay.addWidget(titled_card("Similar names: are they the same?", self.review))
        lay.addLayout(buttons)
        lay.addWidget(titled_card("Merged names", self.merged))
        lay.addWidget(InfoBanner("Sources: NSE bulk and block deals, SAST disclosures, shareholding patterns and confirmed SEBI orders. "
                                 "Hollow dots are everyday traders; their links count for a tenth."))

    def refresh(self) -> None:
        self.load(_overview, on_result=self._loaded)

    def _loaded(self, r: dict) -> None:
        self.c_model.set_rows([{**c, "stocks_text": ", ".join(c["stock_names"][:12])} for c in r["clusters"]])
        self.r_model.set_rows(r["reviews"])
        self.m_model.set_rows(r["merges"])
        if not self.graph["nodes"] and r["clusters"]:
            self.clusters.selectRow(0)                 # the map starts on the top cluster instead of empty
        s = r["stats"]
        self.summary.setText(f"{s['entities']:,} entities from {s['names']:,} disclosed names; {s['everyday']:,} everyday traders; "
                             f"{s['days']:,} days of disclosures.")

    # ── map ──
    def _add(self, fetch) -> None:
        """fetch(service, platform, db, filters) → links; merged into the map and laid out in the worker."""
        old = self.graph
        filters = {"types": [self.type.currentData()] if self.type.currentData() else None,
                   "start": self.since.date().toPython(), "end": self.until.date().toPython()}

        def job(db):
            from app.nirikshak_ai.network.layout import layout
            new = fetch(_ns(), _platform(), db, filters)
            nodes = {**old["nodes"], **new["nodes"]}
            links = list({tuple(sorted(x.items())): x for x in old["links"] + new["links"]}.values())
            return {**new, "nodes": nodes, "links": links, "pos": layout(sorted(nodes), [(x["a"], x["b"]) for x in links])}
        self.run(with_session(job), self._draw)

    def _draw(self, g: dict) -> None:
        self.graph = g
        self.scene.clear()
        for x in g["links"]:
            self.scene.addItem(_Link(self, x, g["pos"][x["a"]], g["pos"][x["b"]]))
        for node, info in g["nodes"].items():
            self.scene.addItem(_Node(self, node, info, *g["pos"][node]))
        self.canvas.fitInView(self.scene.itemsBoundingRect().adjusted(-20, -20, 120, 20), Qt.KeepAspectRatio)
        text = f"{len(g['nodes'])} dots, {len(g['links'])} links." if g["links"] else "No disclosed links for this search and these filters."
        self.detail.setText(text + (f" {g['hidden']} more not shown: narrow the dates." if g.get("hidden") else ""))

    def search(self) -> None:
        text = self.find.text().strip()
        if text:
            self.graph = {"nodes": {}, "links": []}
            self._add(lambda ns, p, db, f: ns.neighbourhood(p, db, ns.find_node(db, text), **f))

    def expand(self, node: str) -> None:
        self._add(lambda ns, p, db, f: ns.neighbourhood(p, db, node, **f))

    def show_cluster(self) -> None:
        c = self._selected(self.clusters, self.c_proxy)
        if c:
            self.graph = {"nodes": {}, "links": []}
            self._add(lambda ns, p, db, f: ns.cluster_map(p, db, c["entities"], c["stock_names"], **f))

    def show_link(self, x: dict) -> None:
        label = lambda n: self.graph["nodes"][n]["label"]
        self.detail.setText(f"{LINK_TYPES[x['type']]}: {label(x['a'])} — {label(x['b'])}, {x['day']}{' · ' + x['side'] if x['side'] else ''}. "
                            f"Source: {x['doc']}. {DISCLAIMER}")

    def rebuild(self) -> None:
        self.rebuild_btn.setEnabled(False)
        self.summary.setText("Reading every stored disclosure…")

        def job(db):
            try:
                return _ns().rebuild(_platform(), db) and ""
            except RuntimeError as e:
                return str(e)
        self.run(with_session(job), self._rebuilt)

    def _rebuilt(self, refused: str) -> None:
        self.rebuild_btn.setEnabled(True)
        if refused:
            self.summary.setText(refused)
        else:
            self.refresh()

    # ── names ──
    @staticmethod
    def _selected(table, proxy):
        rows = table.selectionModel().selectedRows()
        return proxy.source_row(rows[0].row()) if rows else None

    @property
    def _who(self) -> str:
        return (self.ctx.settings.reviewer_name or "").strip() or "desktop analyst"

    def decide(self, same: bool) -> None:
        pair = self._selected(self.review, self.r_proxy)
        if pair:
            self.load(_ns().decide, pair["a"], pair["b"], same, self._who, on_result=lambda _: self.refresh())

    def undo(self) -> None:
        m = self._selected(self.merged, self.m_proxy)
        if m:
            self.load(_ns().undo_merge, m["event"], self._who, on_result=lambda _: self.refresh())
