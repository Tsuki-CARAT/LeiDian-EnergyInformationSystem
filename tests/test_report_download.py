"""The chat scope, visible evidence and exported file must agree."""

from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from fastapi.testclient import TestClient
from test_local_forecasts import bundle  # noqa: F401

from realtime.replay_gateway import app


def test_download_and_line_switch(bundle):  # noqa: F811
    context = {}
    with TestClient(app) as client:
        for line, score, observed in [("FDR-91", "0.6000", 1), ("FDR-94", "0.1900", 0)]:
            question = f"结合起报前一小时实况，生成 {line} 线路在 2026-06-15 12:45 起的短临预测未来3小时雷电预警报告。"
            reply = client.post("/api/chat", json={"message": question, "context": context}).json()
            context = reply["context"]
            assert reply["outcome"] == "answered"
            assert reply["answer"].startswith("## " + line)
            assert f"走廊记录到 {observed} 次落雷" in reply["answer"]
            assert score in reply["answer"] and "priority=" not in reply["answer"]
            entry = reply["trace"][-1]["result"]
            data = entry["data"]
            request = dict(
                entry["query"],
                report_id=data["report_id"],
                is_mock=False,
                sidecar_sha256=data["sidecar_sha256"],
            )
            request["time"] = data["frame_time"]
            response = client.post("/api/report/docx", json=request)
            assert response.status_code == 200
            assert "wordprocessingml.document" in response.headers["content-type"]
            with ZipFile(BytesIO(response.content)) as z:
                root = ET.fromstring(z.read("word/document.xml"))
                text = "".join(root.itertext())
                assert len(root.findall(".//{*}tbl")) == 2
                assert text.startswith(line) and score in text
                assert "lightning_points_202606.csv" in text and "towers.csv" in text
                assert "priority=" not in text and "sha256-" not in text
            wrong = dict(request, line_id="FDR-92")
            assert client.post("/api/report/docx", json=wrong).status_code == 409
            assert (
                client.post("/api/report/docx", json=dict(request, markdown="fake")).status_code
                == 422
            )
