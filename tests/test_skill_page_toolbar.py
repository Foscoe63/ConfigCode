"""Regression test: SkillPage toolbar buttons must not clip their labels.

The Skill page is the only page with a split-pane layout, so its toolbar sits
in a narrow column. It uses a FlowLayout so buttons keep their full text width
and wrap onto another row instead of being compressed by a QHBoxLayout.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture
def skill_module(monkeypatch):
    pytest.importorskip("PyQt5")
    pytest.importorskip("qfluentwidgets")

    from PyQt5.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    import opencode_config_manager_fluent as occm

    monkeypatch.setattr(
        occm.SkillDiscovery, "discover_all", classmethod(lambda cls: [])
    )
    return app, occm


def test_skill_page_toolbar_buttons_fit_at_narrow_width(skill_module):
    app, occm = skill_module
    from qfluentwidgets import FlowLayout, PushButton

    previous_language = occm._lang_manager._current_language
    occm._lang_manager._current_language = "en_US"
    try:
        page = occm.SkillPage(
            SimpleNamespace(opencode_config={}, ohmyopencode_config={})
        )
        page.resize(540, 650)
        page.show()
        for _ in range(5):
            app.processEvents()
        try:
            expected = {
                occm.tr("skill.skill_market"),
                occm.tr("skill.install_skill"),
                occm.tr("skill.check_updates"),
                occm.tr("skill.refresh"),
            }
            buttons = [
                button
                for button in page.findChildren(PushButton)
                if button.text() in expected
            ]
            assert {button.text() for button in buttons} == expected
            for button in buttons:
                assert button.width() >= button.sizeHint().width(), (
                    f"{button.text()!r} is clipped: "
                    f"width={button.width()} < sizeHint={button.sizeHint().width()}"
                )
            assert page.findChildren(FlowLayout), "Skill toolbar should use FlowLayout"
        finally:
            page.close()
    finally:
        occm._lang_manager._current_language = previous_language
