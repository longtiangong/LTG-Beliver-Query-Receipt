# 龍天宮信徒查詢及收據系統

以 Streamlit 建置的信徒資料查詢、收據列印及收支彙整系統。信徒資料、收入與支出紀錄透過 Google Apps Script 與 Google 試算表存取；收據 PDF 儲存於設定的 Google Drive 資料夾。

## 功能

- **信徒資料**：輸入姓名確認信徒後，可用手機查找相同聯絡人的家人；沒有手機時可改用住址查找。也可新增信徒資料至 Google 試算表。
- **收入內容**：選擇收入科目與規格、輸入人數及金額，建立收入紀錄與收據 PDF，並提供 A5 收執聯／存根聯預覽及列印。
- **支出內容**：依支出科目選擇規格，輸入詳細內容與金額，建立支出紀錄及收據 PDF。
- **收支比較圖表**：按開立月份彙整收入、支出及系統備註，分別顯示收支明細彙總與比較圖表，並提供科目、規格篩選。

## 程式結構

- `believer.py`：可獨立執行的信徒資料查詢與新增系統，包含登入及 Google Apps Script 存取功能。
- `finance.py`：可獨立執行的收入內容、支出內容、收據列印及收支彙總圖表系統，包含登入及所需的 API／PDF 工具。
- `app.py`：舊版整合入口；直接執行 `believer.py` 或 `finance.py` 不需要使用此檔。

## 安裝與啟動

建議使用 Python 3.10 或更新版本。
以下指令擇一執行；信徒與收支系統是兩個獨立的 Streamlit 應用程式。

### macOS（終端機）

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
streamlit run believer.py
# 或執行收入與支出系統
streamlit run finance.py
```

### Windows（PowerShell）

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
streamlit run believer.py
# 或執行收入與支出系統
streamlit run finance.py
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
