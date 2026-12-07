"""Read numbers from a published Power BI semantic model, exactly as report users see them.

Checking the warehouse table under a report isn't enough: measures, filters and relationships in the
model can still change the number. So the target side of a check can be the published model itself,
queried with DAX through the Power BI REST API (executeQueries).

Sign-in uses a service principal (an app registration with access to the workspace), never a
personal username and password. Settings come from environment variables:
    PBI_TENANT_ID, PBI_CLIENT_ID, PBI_CLIENT_SECRET
"""
from __future__ import annotations

import os
import time

import pandas as pd
import requests

API = "https://api.powerbi.com/v1.0/myorg"
SCOPE = ["https://analysis.windows.net/powerbi/api/.default"]


def service_principal_token() -> str:
    import msal  # only needed when a Power BI target is used

    app = msal.ConfidentialClientApplication(
        os.environ["PBI_CLIENT_ID"],
        authority=f"https://login.microsoftonline.com/{os.environ['PBI_TENANT_ID']}",
        client_credential=os.environ["PBI_CLIENT_SECRET"],
    )
    result = app.acquire_token_for_client(scopes=SCOPE)
    if "access_token" not in result:
        raise RuntimeError(f"Power BI sign-in failed: {result.get('error_description')}")
    return result["access_token"]


class RefreshFailed(RuntimeError):
    pass


class PowerBIModel:
    def __init__(self, workspace_id: str, dataset_id: str, token: str | None = None, session=None):
        self.base = f"{API}/groups/{workspace_id}/datasets/{dataset_id}"
        self.session = session or requests.Session()
        self.session.headers["Authorization"] = f"Bearer {token or service_principal_token()}"

    def wait_for_refresh(self, timeout_min: float = 30, poll_sec: float = 60) -> dict:
        """Don't check numbers mid-refresh: wait for the latest refresh to finish, stop if it failed.

        The API reports a refresh in progress as status 'Unknown'.
        """
        deadline = time.monotonic() + timeout_min * 60
        while True:
            r = self.session.get(f"{self.base}/refreshes?$top=1", timeout=30)
            r.raise_for_status()
            runs = r.json().get("value", [])
            if not runs:
                return {}
            latest = runs[0]
            status = latest.get("status")
            if status == "Completed":
                return latest
            if status in ("Failed", "Disabled", "Cancelled"):
                raise RefreshFailed(f"Latest refresh {status.lower()} at {latest.get('endTime')}. "
                                    "Not checking numbers from a failed refresh.")
            if time.monotonic() > deadline:
                raise TimeoutError(f"Refresh still running after {timeout_min} minutes.")
            time.sleep(poll_sec)

    def query(self, dax: str) -> pd.DataFrame:
        r = self.session.post(f"{self.base}/executeQueries", json={"queries": [{"query": dax}]}, timeout=120)
        r.raise_for_status()
        rows = r.json()["results"][0]["tables"][0].get("rows", [])
        df = pd.DataFrame(rows)
        # executeQueries names columns like "[value]" or "Calendar[Month]"; keep the part in brackets
        df.columns = [c.rsplit("[", 1)[-1].rstrip("]") for c in df.columns]
        return df


def from_config(cfg: dict) -> PowerBIModel:
    model = PowerBIModel(os.environ[cfg.get("workspace_env", "PBI_WORKSPACE_ID")],
                         os.environ[cfg.get("dataset_env", "PBI_DATASET_ID")])
    if cfg.get("wait_for_refresh", True):
        model.wait_for_refresh(cfg.get("timeout_min", 30), cfg.get("poll_sec", 60))
    return model
