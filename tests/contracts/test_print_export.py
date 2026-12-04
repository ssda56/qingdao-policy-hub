from fastapi.testclient import TestClient

from app.main import app


def test_questionnaire_page_has_print_export_markup() -> None:
    response = TestClient(app).get("/")
    assert response.status_code == 200
    html = response.text
    assert "一键导出 PDF 报告" in html
    assert "青岛青年政策匹配报告" in html
    assert "print-conditions" in html
    assert "@media print" in html
    assert "window.print()" in html
    assert "policy-card" in html
    assert "official-url-text" in html
    assert "print-history" in html
