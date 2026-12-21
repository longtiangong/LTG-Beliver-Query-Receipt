# 龍天宮信徒查詢及收據系統

以 Streamlit 建置的信徒資料查詢、收據列印及收支彙整系統。信徒資料、收入與支出紀錄透過 Google Apps Script 與 Google 試算表存取。

## 功能

- **信徒資料**：查詢同住家人資料、新增信徒資料。
- **收入收據**：建立收入項目、計算金額、儲存收據並列印 A5 收執聯與存根聯。
- **支出內容**：依支出科目及規格建立支出紀錄與收據。
- **收支比較圖表**：按開立月份彙整收入、支出與系統備註，並提供科目及規格篩選。

## 程式結構

- `app.py`：Streamlit 入口、登入、側欄導覽及共用 Google Apps Script／收據工具。
- `believer.py`：信徒資料查詢與新增頁面。
- `finance.py`：收入、支出收據及收支彙總圖表頁面。

## 安裝與啟動

建議使用 Python 3.10 或更新版本。

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

Windows PowerShell 啟用虛擬環境：

```powershell
.venv\Scripts\Activate.ps1
```

## Streamlit Secrets 設定

建立 `.streamlit/secrets.toml`，填入部署環境提供的值：

```toml
SYSTEM_PASSWORD = "系統登入密碼"
DATA_PASSWORD = "信徒資料解鎖密碼"
GAS_URL = "Google Apps Script Web App URL"
GAS_API_KEY = "Google Apps Script API 金鑰"
RECEIPT_PDF_FOLDER_ID = "Google Drive 收據 PDF 資料夾 ID"
SHEET_INCOME_CATEGORY_ID = "收入科目試算表 ID"
SHEET_EXPENSE_CATEGORY_ID = "支出科目試算表 ID"
```

請勿將真實密碼、API 金鑰或私人試算表資訊提交至版本控制。收入科目試算表需提供「收入科目金額」工作表，支出科目試算表需提供「支出科目」工作表；兩者都需包含「科目」、「規格」及「金額(元)」欄位。Google Apps Script 亦須部署支援本系統所呼叫操作的 Web App。
