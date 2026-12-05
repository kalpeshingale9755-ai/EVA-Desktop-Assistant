"""Read-only diagnostic tool for Gemini API and EVA Brain settings.

Usage:
    cd EVA
    .\\.venv\\Scripts\\python.exe tools/diagnose_gemini.py
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

# Ensure EVA root is on sys.path
EVA_ROOT = Path(__file__).resolve().parents[1]
if str(EVA_ROOT) not in sys.path:
    sys.path.insert(0, str(EVA_ROOT))

from eva.brain.brain_settings import BrainSettings, load_env_file
from eva.brain.gateway import GeminiGateway, GatewayUnavailable, GatewayTimeout, GatewayRateLimited


def mask_key(k: str) -> str:
    if not k:
        return "<not set>"
    if len(k) <= 4:
        return "***"
    return "..." + k[-4:]


def check_env_scopes():
    keys = ("EVA_LLM_MODEL", "EVA_LLM_PROVIDER", "GEMINI_API_KEY", "EVA_WAKE_WORD_ENABLED", "EVA_HOTKEY")
    print("\n--- Environment Variable Scopes ---")
    for k in keys:
        proc = os.environ.get(k)
        # Windows-specific registry/scope lookup if on Windows
        user = None
        mach = None
        if os.name == "nt":
            import winreg
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as hk:
                    user, _ = winreg.QueryValueEx(hk, k)
            except OSError:
                user = None
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment") as hk:
                    mach, _ = winreg.QueryValueEx(hk, k)
            except OSError:
                mach = None

        m_proc = mask_key(proc) if k == "GEMINI_API_KEY" else (proc or "<not set>")
        m_user = mask_key(user) if k == "GEMINI_API_KEY" else (user or "<not set>")
        m_mach = mask_key(mach) if k == "GEMINI_API_KEY" else (mach or "<not set>")
        print(f"  {k:22} | Process: {m_proc:15} | User: {m_user:12} | Machine: {m_mach:12}")


def print_runtime_settings(s: BrainSettings):
    print("\n--- Final Runtime Settings ---")
    print(f"  Provider       : {s.provider}")
    print(f"  Model          : {s.model}")
    print(f"  Enabled        : {s.enabled}")
    print(f"  Base URL       : {s.base_url}")
    print(f"  Timeout (s)    : {s.timeout_seconds}")
    print(f"  API Key        : {mask_key(s.api_key)}")


def test_model_via_gateway(base_settings: BrainSettings, model_name: str, timeout: float = 12.0):
    import dataclasses
    s = dataclasses.replace(base_settings, model=model_name, timeout_seconds=timeout)
    gw = GeminiGateway(s)

    start = time.perf_counter()
    try:
        ans = gw.generate(
            system_prompt="You are a helpful desktop assistant. Reply in brief JSON.",
            messages=[("user", "how are you")],
            response_mime_type="application/json",
        )
        elapsed = time.perf_counter() - start
        preview = " ".join(ans.split())
        if len(preview) > 70:
            preview = preview[:70] + "..."
        print(f"  [{model_name:22}] -> OK ({elapsed:.2f}s) | Reply: {preview}")
    except GatewayUnavailable as exc:
        elapsed = time.perf_counter() - start
        print(f"  [{model_name:22}] -> FAILED ({elapsed:.2f}s) | GatewayUnavailable: {exc}")
    except GatewayTimeout as exc:
        elapsed = time.perf_counter() - start
        print(f"  [{model_name:22}] -> TIMEOUT ({elapsed:.2f}s) | GatewayTimeout: {exc}")
    except GatewayRateLimited as exc:
        elapsed = time.perf_counter() - start
        print(f"  [{model_name:22}] -> RATE LIMITED ({elapsed:.2f}s) | {exc}")
    except Exception as exc:
        elapsed = time.perf_counter() - start
        print(f"  [{model_name:22}] -> ERROR ({elapsed:.2f}s) | {type(exc).__name__}: {exc}")


def main():
    print("=" * 60)
    print(" EVA Gemini & Brain Runtime Diagnosis")
    print("=" * 60)

    check_env_scopes()
    settings = BrainSettings.from_env()
    print_runtime_settings(settings)

    if not settings.api_key:
        print("\n[!] GEMINI_API_KEY is not set. Cannot run network tests.")
        return

    models = [
        "gemini-2.5-flash-lite",
        "gemini-3.5-flash",
        "gemini-3.5-flash-lite",
        "gemini-flash-latest",
    ]

    print("\n--- Testing Models via EVA GeminiGateway (Timeout = 12s) ---")
    for m in models:
        test_model_via_gateway(settings, m, timeout=12.0)

    print("\n--- Testing Model Latencies (Extended Timeout = 30s) ---")
    for m in ["gemini-3.5-flash-lite", "gemini-3.5-flash"]:
        test_model_via_gateway(settings, m, timeout=30.0)

    print("\n" + "=" * 60)
    print(" Diagnosis complete.")
    print("=" * 60)


if __name__ == "__main__":
    main()
