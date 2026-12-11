# IP India Trademark Data Extraction & Daily Status API

Enterprise-grade, highly resilient REST API service for querying live trademark application status, extracting complete trademark records, and syncing data directly with PostgreSQL.

---

## Key Features

1. **Daily Application Live Status Sync API**:
   - `POST /api/v1/status/{application_number}/sync`: Queries the official IP India portal live and syncs the status to the master database.
   - Clean, lightweight response containing only essential application attributes.

2. **Trademark Application Details API**:
   - `GET /api/v1/trademark/record/{application_number}`: Retrieves complete trademark details with auto-scrape fallback.
   - Zero duplicated keys and zero document clutter.

3. **Dual-Racing Multi-Account Gmail IMAP OTP Engine**:
   - Concurrently triggers authentication across primary and backup accounts.
   - Fastest OTP retrieval wins the race, establishes session, and cancels competing threads.

4. **PostgreSQL Asynchronous Non-Blocking Logging**:
   - All API hits, scraper lifecycle events, and exceptions are logged into dedicated PostgreSQL tables (`api_hit_logs`, `scraper_audit_logs`, `system_error_logs`) with request correlation tracing (`X-Request-ID`).

5. **Extended Math & Word CAPTCHA Solver + RSA Encryption**:
   - Solves addition, subtraction, multiplication, word-based numbers, and positional digit queries.
   - Implements PKCS#1 v1.5 RSA public key encryption for payload submission.

6. **Trademark Journal & Logo Image Extraction Engine**:
   - Automated scraping of weekly IP India Trademark Journals.
   - High-speed concurrent PDF downloads with automatic integrity verification (`%PDF-`).
   - Deep data parsing via PyMuPDF (fitz) into structured trademark fields.
   - High-resolution logo extraction and specimen plate generation (`.jpg`) with direct image downloading.
   - Export journals to Excel (`.xlsx`) with clickable image links.

---

## Tech Stack & Prerequisites

- **Python 3.10+**
- **FastAPI** + **Uvicorn**
- **PostgreSQL / SQLite** + **SQLAlchemy** + **Psycopg 3**
- **PyMuPDF (fitz)** + **Pillow** (High-speed PDF & Image extraction)
- **Requests**, **BeautifulSoup4**, **Parsel**, **imap-tools**, **cryptography**


---

## Installation & Setup

1. **Clone the repository:**
   ```bash
   git clone https://github.com/Niraj1321/Trademark-Data-Extraction-Api.git
   cd Trademark-Data-Extraction-Api
   ```

2. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure Environment Variables:**
   Copy `.env.example` to `.env` and fill in your database and Gmail IMAP credentials:
   ```env
   # Server
   HOST=0.0.0.0
   PORT=8000

   # Database
   DATABASE_URL=postgresql+psycopg://username:password@localhost:5432/Trademark_data_api

   # Primary Account 1
   EMAIL=your_email_1@gmail.com
   APP_PASSWORD=your_app_password_1

   # Secondary Account 2 (Dual-Racing Partner)
   EMAIL_2=your_email_2@gmail.com
   APP_PASSWORD_2=your_app_password_2
   ```

4. **Run the API Server:**
   ```bash
   uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
   ```

5. **Interactive Swagger Documentation:**
   Open [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) in your browser.

---

## API Endpoints

### 1. Fetch Live Status & Sync
- **Endpoint**: `POST /api/v1/status/{application_number}/sync`
- **Response**:
```json
{
  "success": true,
  "application_number": "7044534",
  "applicant_name": "URBAN COURIERWALA PRIVATE LIMITED",
  "tm_applied_for": "Urban Courierwala - COMPARE SELECT SHIP (With Device)",
  "class_number": "35",
  "current_status": "Under Examination",
  "last_synced_at": "2026-09-17T01:47:35.817757+05:30"
}
```

### 2. Get Stored / Live Trademark Record
- **Endpoint**: `GET /api/v1/trademark/record/{application_number}`
- **Response**:
```json
{
  "success": true,
  "application_number": "7044534",
  "applicant_name": "URBAN COURIERWALA PRIVATE LIMITED",
  "status": "Under Examination",
  "filing_date": "04/06/2025",
  "class_number": "35",
  "tm_applied_for": "Urban Courierwala - COMPARE SELECT SHIP (With Device)",
  "tm_type": "DEVICE",
  "filing_mode": "e-Filing",
  "user_detail": "Proposed to be used",
  "publication_details": "Journal No. : 0-0 Dated:",
  "valid_upto": "",
  "additional_details": {
    "Appropriate Office": "MUMBAI",
    "State": "MAHARASHTRA",
    "Country": "India",
    "TM Category": "TRADE MARK",
    "Proprietor Address": "PL - 24 A, Kapila H Socy, S NO 98/2, Gokhalenagar, Haveli, Pune – 411016, Maharashtra",
    "Email Id": "****startupwala.com",
    "Attorney name": "NADAR VENNILA[4118]",
    "Attorney Address": "C-102, Calypso, Bloomfield, Amit Enterprises Housing,Nr. Gold Gym, NH-4, Mumbai-Bangalore Highway,Sinhagad Road, Ambegaon (BK), Pune-411 046",
    "Goods & Service Details": "[CLASS : 35] Advertising; Business management, organization and administration; Office functions"
  },
  "last_synced_at": "2026-09-17T01:47:35.817757+05:30",
  "created_at": "2026-09-17T01:14:17.356956+05:30",
  "updated_at": "2026-09-17T01:47:35.817757+05:30"
}
```

### 3. Automatic Journal Scrape & Direct ZIP Download (Data + Photos)
- **Endpoint**: `GET /api/v1/journal/download-zip` (or `POST`)
- **Query Parameters**:
  - `journal_number`: `"latest"` or specific journal number (e.g. `"2150"`)
  - `max_parts`: Limit number of PDF parts (optional, e.g. `1` for Part-1)
  - `max_pages`: Limit pages per part for quick testing (optional, e.g. `50`)
  - `class_number`: Filter Excel by class 1-45 (optional)
  - `force_refresh`: Re-scrape from IP India even if cached (default: `false`)
- **Response**: Direct ZIP Archive (`Trademark_Journal_{journal_number}.zip`) containing:
  - `Trademark_Journal_{journal_number}_Data.xlsx` (Complete tabular dataset)
  - `photos/` folder containing all extracted trademark logo images (`<Application_Number>.jpg`)
  - `README.txt` (Extraction timestamp, totals, and package documentation)

---

## License
MIT License.
