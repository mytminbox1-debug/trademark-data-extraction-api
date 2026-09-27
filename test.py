import os
import time
import requests
import pandas as pd
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

# Paths
INPUT_EXCEL_PATH = r"C:\Users\Aman\Downloads\Trade mark.xlsx"
OUTPUT_EXCEL_PATH = r"C:\Users\Aman\Downloads\Trade_mark_synced_output.xlsx"
API_BASE_URL = "https://web-production-8571f.up.railway.app"

# Concurrency & Batch Settings
MAX_WORKERS = 3  # Number of parallel workers
FORCE_REFRESH = False


def sync_single_trademark(app_no: str, index: int, total: int, max_retries: int = 3) -> dict:
    """Syncs a single trademark number via the deployed Railway API with automatic retry."""
    url = f"{API_BASE_URL}/api/v1/status/{app_no}/sync"
    params = {"force_refresh": str(FORCE_REFRESH).lower()}
    headers = {
        "accept": "*/*",
        "content-type": "application/x-www-form-urlencoded",
    }

    last_error = ""
    for attempt in range(1, max_retries + 1):
        t0 = time.time()
        try:
            response = requests.post(url, params=params, headers=headers, timeout=120)
            latency = time.time() - t0

            if response.status_code == 200:
                data = response.json()
                status = data.get("current_status") or data.get("status") or "Extracted"
                applicant = data.get("applicant_name", "")
                tm_name = data.get("tm_applied_for", "")
                class_no = data.get("class_number", "")
                print(f"[{index}/{total}] ✅ #{app_no} | Status: {status} | TM: {tm_name[:20]} | ({latency:.2f}s)")
                return {
                    "trademark Numbers": app_no,
                    "status": status,
                    "applicant_name": applicant,
                    "tm_applied_for": tm_name,
                    "class_number": class_no,
                    "api_status_code": 200,
                    "error": None
                }
            elif response.status_code == 404:
                print(f"[{index}/{total}] ⚠️ #{app_no} | Record Not Found (404) | ({latency:.2f}s)")
                return {
                    "trademark Numbers": app_no,
                    "status": "Record Not Found",
                    "applicant_name": "",
                    "tm_applied_for": "",
                    "class_number": "",
                    "api_status_code": 404,
                    "error": "Record Not Found on IP India"
                }
            else:
                last_error = f"HTTP {response.status_code}: {response.text[:80]}"
                if attempt < max_retries:
                    time.sleep(2 * attempt)
                    continue
                print(f"[{index}/{total}] ⚠️ #{app_no} | HTTP {response.status_code} | ({latency:.2f}s)")
                return {
                    "trademark Numbers": app_no,
                    "status": f"HTTP {response.status_code}",
                    "applicant_name": "",
                    "tm_applied_for": "",
                    "class_number": "",
                    "api_status_code": response.status_code,
                    "error": response.text[:100]
                }
        except Exception as e:
            latency = time.time() - t0
            last_error = str(e)
            if attempt < max_retries:
                time.sleep(2 * attempt)
                continue
            print(f"[{index}/{total}] ❌ #{app_no} | Error: {e} | ({latency:.2f}s)")
            return {
                "trademark Numbers": app_no,
                "status": "Failed",
                "applicant_name": "",
                "tm_applied_for": "",
                "class_number": "",
                "api_status_code": 0,
                "error": last_error
            }


def main():
    if not os.path.exists(INPUT_EXCEL_PATH):
        print(f"Error: Input file not found at '{INPUT_EXCEL_PATH}'")
        return

    print("=" * 70)
    print(f"Reading Input Excel: {INPUT_EXCEL_PATH}")
    df = pd.read_excel(INPUT_EXCEL_PATH)
    print(f"Found {len(df)} records to sync.")
    print("=" * 70)

    # Detect application number column
    app_col = None
    for col in df.columns:
        if "number" in str(col).lower() or "trademark" in str(col).lower() or "app" in str(col).lower():
            app_col = col
            break
    if not app_col:
        app_col = df.columns[0]

    app_numbers = [str(val).strip().split(".")[0] for val in df[app_col].dropna()]
    total_count = len(app_numbers)

    results = []
    print(f"\nStarting Sync for {total_count} trademarks with {MAX_WORKERS} workers...\n")

    start_total_time = time.time()

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {
            executor.submit(sync_single_trademark, app_no, i + 1, total_count): app_no
            for i, app_no in enumerate(app_numbers)
        }

        for future in as_completed(futures):
            res = future.result()
            results.append(res)

            # Checkpoint: Save progress every 25 records
            if len(results) % 25 == 0 or len(results) == total_count:
                temp_df = pd.DataFrame(results)
                temp_df.to_excel(OUTPUT_EXCEL_PATH, index=False)
                print(f"\n💾 [Checkpoint] Saved {len(results)}/{total_count} records to '{OUTPUT_EXCEL_PATH}'\n")

    total_time = time.time() - start_total_time
    print("=" * 70)
    print(f"🎉 Completed all {total_count} trademarks in {total_time / 60:.2f} minutes!")
    print(f"📁 Final Synced Output File: {OUTPUT_EXCEL_PATH}")
    print("=" * 70)


if __name__ == "__main__":
    main()
