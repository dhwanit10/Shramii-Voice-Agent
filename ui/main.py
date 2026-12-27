"""The console. Run from the project root:  streamlit run ui/main.py"""

from __future__ import annotations

import sys
from collections.abc import Callable
from importlib import import_module
from pathlib import Path
from threading import Thread

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import streamlit as st  # noqa: E402

from app import config  # noqa: E402
from ui import components as c  # noqa: E402
from ui import shared, theme  # noqa: E402

# (module in ui/views and address, title in the menu)
PAGES = [
    ("dashboard", "Dashboard"),
    ("call", "Call a customer"),
    ("batch", "Call everyone"),
    ("schedule", "Schedule"),
    ("cases", "Cases for a person"),
    ("ask", "Ask a question"),
    ("logs", "Call logs"),
]


@st.cache_resource(show_spinner=False)
def prepare() -> None:
    """Once per server: set up LangSmith, then load the slow AI packages in the background."""
    config.export_langsmith_environment()
    Thread(target=import_module, args=("app.simulation.batch",), daemon=True).start()


def opener(name: str) -> Callable[[], None]:
    """Load a page only when it is opened, so the dashboard does not wait for the AI packages."""

    def render() -> None:
        with st.spinner("Opening the page"):
            module = import_module(f"ui.views.{name}")
        module.render()

    return render


st.set_page_config(page_title="Shramii console", layout="wide")
theme.load_css()
c.brand("Shramii", "Repair visit calls")
page = st.navigation(
    [
        st.Page(shared.safe(opener(name)), title=title, url_path=name, default=index == 0)
        for index, (name, title) in enumerate(PAGES)
    ]
)
shared.safe(prepare)()
shared.safe(shared.sidebar)()
page.run()
