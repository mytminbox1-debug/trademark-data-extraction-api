# Client API Testing & Integration Guide
### IP India Trademark Data Extraction & Bulk Sync API

Welcome! This guide explains how to test our live **IP India Trademark API** using:
1. **Single Application Status Sync**
2. **Single Full Trademark Record Extraction**
3. **Bulk File Upload (Excel `.xlsx`, `.csv`, `.txt`) -> Combined JSON Output (Single Request)**
4. **Bulk JSON List -> Combined JSON Output**

---

## 🔑 Your Testing API Authentication Key
Every request requires this API Key passed via header or query parameter:
```text
5b5eb2272c3b83afe5d220ba84bdd2f5465394b8068e7ff755ea490dda30b75d
```

* **Interactive Swagger UI (Browser Testing)**: [https://web-production-8571f.up.railway.app/docs](https://web-production-8571f.up.railway.app/docs)

---

## 🚀 1. Bulk File Upload API (Excel / CSV / TXT -> Combined JSON)

### What it does:
Upload an entire Excel spreadsheet (like your `Trade mark.xlsx`), CSV, or TXT file in **one single HTTP request**. The server extracts all trademark application numbers from the file, queries IP India live, and returns **one combined JSON response** containing all the trademark details.

* **Method**: `POST`
* **URL**: `https://web-production-8571f.up.railway.app/api/v1/trademark/bulk/upload`
* **Form Data**: `file` (Upload `.xlsx`, `.xls`, `.csv`, or `.txt`)
* **Query Parameters**:
  * `force_refresh` *(bool, optional, default: false)*: Set `true` to force live scraping from IP India even if cached.
  * `max_limit` *(int, optional, default: 500)*: Maximum application numbers to process.

### cURL Command:
```bash
curl -X 'POST' \
  'https://web-production-8571f.up.railway.app/api/v1/trademark/bulk/upload?force_refresh=false&max_limit=100' \
  -H 'accept: application/json' \
  -H 'X-API-Key: 5b5eb2272c3b83afe5d220ba84bdd2f5465394b8068e7ff755ea490dda30b75d' \
  -F 'file=@/path/to/your/Trade_mark.xlsx'
```

### Combined JSON Response Output:
```json
{
  "success": true,
  "filename": "Trade_mark.xlsx",
  "total_found": 100,
  "total_processed": 100,
  "successful_count": 98,
  "failed_count": 2,
  "data": [
    {
      "Application_Number": "7044535",
      "Class": "35",
      "Status": "Under Examination",
      "Applicant_Name": "SAMPLE TRADING COMPANY",
      "TM_Applied_For": "BRAND LOGO (Device)",
      "Filing_Date": "15/09/2026",
      "Appropriate_Office": "Delhi",
      "Attorney_Name": "LEGAL PARTNERS",
      "Goods_Service_Details": "Advertising; business management; office functions...",
      "source": "live_portal"
    },
    {
      "Application_Number": "7044534",
      "Class": "35",
      "Status": "Under Examination",
      "Applicant_Name": "URBAN COURIERWALA PRIVATE LIMITED",
      "TM_Applied_For": "Urban Courierwala",
      "Filing_Date": "15/09/2026",
      "Appropriate_Office": "Delhi",
      "Attorney_Name": "ADVOCATE SHARMA",
      "Goods_Service_Details": "Courier services, transport, logistics...",
      "source": "database_cache"
    }
  ],
  "errors": [
    {
      "application_number": "9999999",
      "error": "Trademark application #9999999 not found on official IP India portal."
    }
  ]
}
```

---

## 🚀 2. Bulk JSON List API (Direct Array -> Combined JSON)

If your app or script already has an array of numbers and doesn't want to create a file:

* **Method**: `POST`
* **URL**: `https://web-production-8571f.up.railway.app/api/v1/trademark/bulk/list`

### cURL Command:
```bash
curl -X 'POST' \
  'https://web-production-8571f.up.railway.app/api/v1/trademark/bulk/list' \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: 5b5eb2272c3b83afe5d220ba84bdd2f5465394b8068e7ff755ea490dda30b75d' \
  -d '{
    "application_numbers": ["7044535", "7044534", "7044530", "7044520"],
    "force_refresh": false
  }'
```

---

## 📌 3. Single Application Status Sync API (Fastest ~2s)

* **Method**: `POST`
* **URL**: `https://web-production-8571f.up.railway.app/api/v1/status/{application_number}/sync`

### cURL Command:
```bash
curl -X 'POST' \
  'https://web-production-8571f.up.railway.app/api/v1/status/7055689/sync?force_refresh=false' \
  -H 'accept: */*' \
  -H 'X-API-Key: 5b5eb2272c3b83afe5d220ba84bdd2f5465394b8068e7ff755ea490dda30b75d' \
  -d ''
```

---

## 📌 4. Single Full Trademark Record API

* **Method**: `GET`
* **URL**: `https://web-production-8571f.up.railway.app/api/v1/trademark/record/{application_number}`

### cURL Command:
```bash
curl -X 'GET' \
  'https://web-production-8571f.up.railway.app/api/v1/trademark/record/7099892?force_refresh=false' \
  -H 'accept: */*' \
  -H 'X-API-Key: 5b5eb2272c3b83afe5d220ba84bdd2f5465394b8068e7ff755ea490dda30b75d'
```

---

## 🎯 Verified Application Numbers to Test

| Application Number | Class | What to Test |
| :---: | :---: | :--- |
| **`7044535`** | 35 | Live Status & Full Record |
| **`7044534`** | 35 | Live Status & Full Record |
| **`7044530`** | 35 | Live Status & Full Record |
| **`7044520`** | 35 | Live Status & Full Record |
| **`7055689`** | 35 | Live Status & Full Record |
| **`7099892`** | 42 | Technology / Software Class |

---

## 🖥️ Interactive Swagger Browser Testing
1. Open **[https://web-production-8571f.up.railway.app/docs](https://web-production-8571f.up.railway.app/docs)**
2. Click **Authorize** (green lock icon) -> enter API Key: `5b5eb2272c3b83afe5d220ba84bdd2f5465394b8068e7ff755ea490dda30b75d` -> click Authorize.
3. Scroll to **`POST /api/v1/trademark/bulk/upload`** -> Click **Try it out** -> Choose your Excel file -> Click **Execute**!
