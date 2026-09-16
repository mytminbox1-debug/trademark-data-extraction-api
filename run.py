import os
import uvicorn
from dotenv import load_dotenv

load_dotenv()

if __name__ == "__main__":
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8000"))
    reload = os.getenv("DEBUG", "true").lower() == "true"
    
    print(f"Starting Trademark Data Extraction API on http://{host}:{port}")
    print(f"Swagger API Documentation available at: http://127.0.0.1:{port}/docs")
    
    uvicorn.run("app.main:app", host=host, port=port, reload=reload)
