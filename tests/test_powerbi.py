import pytest

from trustcheck.powerbi import PowerBIModel, RefreshFailed


class FakeResponse:
    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data

    def raise_for_status(self):
        pass


class FakeSession:
    def __init__(self, refresh_statuses=(), rows=None):
        self.headers = {}
        self.statuses = list(refresh_statuses)
        self.rows = rows or []

    def get(self, url, timeout=None):
        status = self.statuses.pop(0)
        return FakeResponse({"value": [{"status": status, "endTime": "2026-12-07T06:00:00Z"}]})

    def post(self, url, json=None, timeout=None):
        return FakeResponse({"results": [{"tables": [{"rows": self.rows}]}]})


def model(session):
    return PowerBIModel("ws", "ds", token="t", session=session)


def test_waits_while_refresh_is_running_then_continues():
    s = FakeSession(["Unknown", "Unknown", "Completed"])
    assert model(s).wait_for_refresh(poll_sec=0)["status"] == "Completed"
    assert s.statuses == []


def test_stops_when_the_refresh_failed():
    with pytest.raises(RefreshFailed):
        model(FakeSession(["Failed"])).wait_for_refresh(poll_sec=0)


def test_dax_column_names_are_cleaned():
    s = FakeSession(rows=[{"Calendar[month]": "2026-11", "[value]": 10.5}])
    df = model(s).query("EVALUATE ...")
    assert list(df.columns) == ["month", "value"] and df.value.iloc[0] == 10.5
