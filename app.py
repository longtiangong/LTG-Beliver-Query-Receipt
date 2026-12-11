import base64
import datetime
import html
import re
import secrets
from decimal import Decimal, InvalidOperation
from io import BytesIO
from urllib.parse import urlencode

import qrcode
import requests
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from reportlab.lib.pagesizes import A5
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

# 頁面基本設定
st.set_page_config(
    page_title="龍天宮信徒查詢及收據系統", page_icon="⛩️", layout="wide"
)

# -----------------------------------------------------------------------------
# 1. 第一重密碼驗證（開啟 App 存取控管）
# -----------------------------------------------------------------------------
if "authenticated" not in st.session_state:
    st.session_state.authenticated = False

if not st.session_state.authenticated:
    st.title("⛩️ 龍天宮管理系統 - 登入")
    pwd_input = st.text_input("請輸入系統開啟密碼", type="password")
    if st.button("確認登入"):
        if pwd_input == st.secrets.get("SYSTEM_PASSWORD", ""):
            st.session_state.authenticated = True
            st.rerun()
        else:
            st.error("密碼不正確，請重新輸入。")
    st.stop()


# -----------------------------------------------------------------------------
# 2. API Helper Function (存取 Google Apps Script)
# -----------------------------------------------------------------------------
GAS_URL = st.secrets.get("GAS_URL", "")
GAS_API_KEY = st.secrets.get("GAS_API_KEY", "")
RECEIPT_PDF_FOLDER_ID = st.secrets.get("RECEIPT_PDF_FOLDER_ID", "")
SHEET_INCOME_CATEGORY_ID = st.secrets.get("SHEET_INCOME_CATEGORY_ID", "")
SHEET_EXPENSE_CATEGORY_ID = st.secrets.get("SHEET_EXPENSE_CATEGORY_ID", "")


def _normalize_option_text(value):
    return "".join(str(value or "").split()).casefold()


def _get_option_subjects(options):
    return list(
        dict.fromkeys(
            str(option.get("科目", "")).strip()
            for option in (options or [])
            if str(option.get("科目", "")).strip()
        )
    )


def _normalize_believer_phone(value):
    return re.sub(r"\D", "", str(value or ""))


def _normalize_believer_address(value):
    return "".join(str(value or "").split()).casefold()


def build_receipt_qr_url(receipt_id):
    separator = "&" if "?" in GAS_URL else "?"
    return f"{GAS_URL}{separator}{urlencode({'receipt': receipt_id})}"


@st.cache_data(ttl=60)
def fetch_believer_data():
    """從 Google Sheet 抓取信徒資料"""
    if not GAS_URL:
        st.error("未設定 GAS_URL，無法讀取 Google Sheet。")
        return None
    try:
        res = requests.get(GAS_URL, timeout=10)
        res.raise_for_status()
    except requests.exceptions.RequestException as e:
        st.error(f"讀取 Google Sheet 發生錯誤: {e}")
        return None

    try:
        data = res.json()
    except requests.exceptions.JSONDecodeError:
        st.error(
            "Google Apps Script 回應不是有效的 JSON。"
            "請檢查 doGet 是否執行成功，並確認 Web App 已部署最新版本。"
        )
        return None

    if isinstance(data, dict) and data.get("status") == "error":
        st.error(f"Google Apps Script 讀取失敗：{data.get('message', '未知錯誤')}")
        return None

    if not isinstance(data, list):
        st.error("Google Apps Script 回傳格式錯誤：預期為資料列清單。")
        return None
    return pd.DataFrame(data)


def save_believer_data(payload):
    """將新信徒資料發送至 Google Sheet"""
    if not GAS_URL:
        st.error("未設定 GAS_URL")
        return False
    try:
        res = requests.post(GAS_URL, json=payload, timeout=10)
        response = res.json()
        if res.status_code == 200 and response.get("status") == "success":
            st.cache_data.clear()  # 清除快取以刷新資料
            return response
        else:
            st.error(f"寫入失敗：{res.text}")
            return False
    except Exception as e:
        st.error(f"寫入發生例外狀況: {e}")
        return False


@st.cache_data(ttl=30)
def fetch_receipt_records():
    """從受 API 金鑰保護的 GAS 端點讀取收據總表"""
    if not GAS_URL:
        st.error("未設定 GAS_URL，無法讀取收據總表。")
        return None
    if not GAS_API_KEY:
        st.error("未設定 GAS_API_KEY，請先完成收據總表 API 金鑰設定。")
        return None
    try:
        res = requests.post(
            GAS_URL,
            json={"action": "listReceipts", "apiKey": GAS_API_KEY},
            timeout=10,
        )
        res.raise_for_status()
        data = res.json()
    except requests.exceptions.RequestException as e:
        st.error(f"讀取收據總表發生錯誤：{e}")
        return None
    except requests.exceptions.JSONDecodeError:
        st.error("讀取收據總表失敗：Google Apps Script 回應不是有效的 JSON。")
        return None

    if (
        not isinstance(data, dict)
        or data.get("status") != "success"
        or not isinstance(data.get("records"), list)
    ):
        message = (
            data.get("message", "回傳格式錯誤")
            if isinstance(data, dict)
            else "回傳格式錯誤"
        )
        st.error(f"讀取收據總表失敗：{message}")
        return None
    return pd.DataFrame(data["records"])


@st.cache_data(ttl=60)
def fetch_receipt_options(category_sheet_id):
    """從受 API 金鑰保護的 GAS 端點讀取收入科目、規格與金額"""
    if not GAS_URL:
        st.error("未設定 GAS_URL，無法讀取收入科目金額。")
        return None
    if not GAS_API_KEY:
        st.error("未設定 GAS_API_KEY，無法讀取收入科目金額。")
        return None
    if not category_sheet_id:
        st.error("未設定 SHEET_INCOME_CATEGORY_ID，無法讀取收入科目金額。")
        return None
    try:
        res = requests.post(
            GAS_URL,
            json={
                "action": "listReceiptOptions",
                "apiKey": GAS_API_KEY,
                "categorySheetId": category_sheet_id,
            },
            timeout=10,
        )
        res.raise_for_status()
        data = res.json()
    except requests.exceptions.RequestException as e:
        st.error(f"讀取收入科目金額發生錯誤：{e}")
        return None
    except requests.exceptions.JSONDecodeError:
        st.error("讀取收入科目金額失敗：Google Apps Script 回應不是有效的 JSON。")
        return None

    if (
        not isinstance(data, dict)
        or data.get("status") != "success"
        or not isinstance(data.get("options"), list)
    ):
        message = (
            data.get("message", "回傳格式錯誤")
            if isinstance(data, dict)
            else "回傳格式錯誤"
        )
        st.error(f"讀取收入科目金額失敗：{message}")
        return None
    options = []
    for option in data["options"]:
        if not isinstance(option, dict):
            st.error("讀取收入科目金額失敗：選項資料格式錯誤。")
            return None
        subject = str(
            option.get("科目") or option.get("主選項") or ""
        ).strip()
        specification = str(
            option.get("規格") or option.get("次選項") or ""
        ).strip()
        if subject:
            options.append(
                {
                    "科目": subject,
                    "規格": specification,
                    "金額": option.get("金額"),
                }
            )
    return options


@st.cache_data(ttl=60)
def fetch_expense_options(category_sheet_id):
    """從受 API 金鑰保護的 GAS 端點讀取支出科目與規格"""
    if not GAS_URL:
        st.error("未設定 GAS_URL，無法讀取支出科目。")
        return None
    if not GAS_API_KEY:
        st.error("未設定 GAS_API_KEY，無法讀取支出科目。")
        return None
    if not category_sheet_id:
        st.error("未設定 SHEET_EXPENSE_CATEGORY_ID，無法讀取支出科目。")
        return None
    try:
        res = requests.post(
            GAS_URL,
            json={
                "action": "listExpenseOptions",
                "apiKey": GAS_API_KEY,
                "categorySheetId": category_sheet_id,
            },
            timeout=10,
        )
        res.raise_for_status()
        data = res.json()
    except requests.exceptions.RequestException as e:
        st.error(f"讀取支出科目發生錯誤：{e}")
        return None
    except requests.exceptions.JSONDecodeError:
        st.error("讀取支出科目失敗：Google Apps Script 回應不是有效的 JSON。")
        return None

    if (
        not isinstance(data, dict)
        or data.get("status") != "success"
        or not isinstance(data.get("options"), list)
    ):
        message = (
            data.get("message", "回傳格式錯誤")
            if isinstance(data, dict)
            else "回傳格式錯誤"
        )
        st.error(f"讀取支出科目失敗：{message}")
        return None
    return data["options"]


def save_expense_record(expense, pdf_bytes):
    """將支出收據及 PDF 寫入指定 Google Sheet 的支出表"""
    if not GAS_URL:
        st.error("未設定 GAS_URL，無法儲存支出。")
        return None
    if not GAS_API_KEY:
        st.error("未設定 GAS_API_KEY，無法儲存支出。")
        return None
    if not RECEIPT_PDF_FOLDER_ID:
        st.error("未設定 RECEIPT_PDF_FOLDER_ID，無法儲存支出 PDF。")
        return None
    try:
        res = requests.post(
            GAS_URL,
            json={
                "action": "saveExpense",
                "apiKey": GAS_API_KEY,
                "expense": expense,
                "pdfBase64": base64.b64encode(pdf_bytes).decode("ascii"),
                "receiptPdfFolderId": RECEIPT_PDF_FOLDER_ID,
            },
            timeout=30,
        )
        res.raise_for_status()
        data = res.json()
    except requests.exceptions.RequestException as e:
        st.error(f"儲存支出發生錯誤：{e}")
        return None
    except requests.exceptions.JSONDecodeError:
        st.error("儲存支出失敗：Google Apps Script 回應不是有效的 JSON。")
        return None

    if not isinstance(data, dict) or data.get("status") != "success":
        message = (
            data.get("message", "回傳格式錯誤")
            if isinstance(data, dict)
            else "回傳格式錯誤"
        )
        st.error(f"儲存支出失敗：{message}")
        return None
    if not isinstance(data.get("record"), dict):
        st.error("儲存支出失敗：Google Apps Script 未回傳支出紀錄。")
        return None
    st.cache_data.clear()
    return data["record"]


@st.cache_data(ttl=60)
def fetch_finance_records():
    """讀取收入表與支出表供收支比較圖表使用"""
    if not GAS_URL:
        st.error("未設定 GAS_URL，無法讀取收支紀錄。")
        return None
    if not GAS_API_KEY:
        st.error("未設定 GAS_API_KEY，無法讀取收支紀錄。")
        return None
    try:
        res = requests.post(
            GAS_URL,
            json={"action": "listFinanceRecords", "apiKey": GAS_API_KEY},
            timeout=10,
        )
        res.raise_for_status()
        data = res.json()
    except requests.exceptions.RequestException as e:
        st.error(f"讀取收支紀錄發生錯誤：{e}")
        return None
    except requests.exceptions.JSONDecodeError:
        st.error("讀取收支紀錄失敗：Google Apps Script 回應不是有效的 JSON。")
        return None

    if (
        not isinstance(data, dict)
        or data.get("status") != "success"
        or not isinstance(data.get("income"), list)
        or not isinstance(data.get("expenses"), list)
    ):
        message = (
            data.get("message", "回傳格式錯誤")
            if isinstance(data, dict)
            else "回傳格式錯誤"
        )
        st.error(f"讀取收支紀錄失敗：{message}")
        return None
    return data


def parse_receipt_amount(value):
    """將選項表中的金額轉為整數；空白或非整數金額交由人工輸入"""
    if value is None or pd.isna(value):
        return None
    text = (
        str(value)
        .strip()
        .replace(",", "")
        .replace("NT$", "")
        .replace("元", "")
    )
    if not text:
        return None
    try:
        amount = Decimal(text)
    except InvalidOperation as error:
        raise ValueError(f"「{value}」不是有效的整數金額。") from error
    if not amount.is_finite() or amount < 0 or amount != amount.to_integral_value():
        raise ValueError(f"「{value}」不是有效的非負整數金額。")
    return int(amount)


def calculate_receipt_item(main_option, sub_option, people, unit_amount):
    item_total = int(people * unit_amount)
    system_note = (
        f"{main_option}{sub_option}人數{people}人"
        f"金額為{item_total:,.0f}元"
    )
    return item_total, system_note


def calculate_expense_item(subject, specification, detail, amount):
    item_amount = int(amount)
    system_note = (
        f"{subject}{specification}{detail}"
        f"金額為{item_amount:,}元"
    )
    return item_amount, system_note


def _chart_amount(value):
    text = str(value or "").strip().replace(",", "").replace("元", "")
    try:
        amount = Decimal(text)
    except InvalidOperation:
        return None
    if not amount.is_finite():
        return None
    return float(amount)


def _chart_lines(value):
    if value is None or pd.isna(value):
        return []
    return [line.strip() for line in str(value).splitlines()]


def _finance_chart_records(frame, record_type):
    records = []
    selected_items = []
    for row in frame.to_dict("records"):
        created_at = pd.to_datetime(row.get("開立時間"), errors="coerce")
        amount = _chart_amount(row.get("金額(元)"))
        if pd.isna(created_at) or amount is None:
            continue
        month = created_at.strftime("%Y-%m")
        records.append({"月份": month, "金額": amount})

        subjects = _chart_lines(row.get("科目"))
        specifications = _chart_lines(row.get("規格"))
        notes = _chart_lines(row.get("系統備註"))
        parsed_items = []
        for index, note in enumerate(notes):
            item_amount = re.search(r"金額為\s*([\d,]+)\s*元", note)
            if not item_amount:
                continue
            parsed_items.append(
                {
                    "月份": month,
                    "類型": record_type,
                    "科目": (
                        str(row.get("科目") or "").strip()
                        if record_type == "支出"
                        else (subjects[index] if index < len(subjects) else "")
                    ),
                    "規格": (
                        specifications[index]
                        if index < len(specifications)
                        else ""
                    ),
                    "金額": float(item_amount.group(1).replace(",", "")),
                    "系統備註": note,
                }
            )
        if parsed_items:
            selected_items.extend(parsed_items)
        else:
            selected_items.append(
                {
                    "月份": month,
                    "類型": record_type,
                    "科目": " ".join(subjects),
                    "規格": " ".join(specifications),
                    "金額": amount,
                    "系統備註": "\n".join(notes),
                }
            )
    return records, selected_items


def build_monthly_finance_panel_data(
    frame, record_type, subject_filter, specification_filter
):
    monthly_totals, items = _finance_chart_records(frame, record_type)
    if not monthly_totals:
        return pd.DataFrame(
            columns=[
                "系統備註",
                "明細金額",
                f"{record_type}總計",
            ]
        ).rename_axis("月份")

    totals = (
        pd.DataFrame(monthly_totals)
        .groupby("月份")["金額"]
        .sum()
        .rename(f"{record_type}總計")
    )
    selected_items = pd.DataFrame(items)
    if subject_filter != "全部":
        selected_items = selected_items[
            selected_items["科目"].astype(str).str.strip() == subject_filter
        ]
    if specification_filter != "全部":
        selected_items = selected_items[
            selected_items["規格"].astype(str).str.strip()
            == specification_filter
        ]

    if selected_items.empty:
        detail_totals = pd.Series(
            0.0, index=totals.index, name="明細金額"
        )
        monthly_notes = pd.Series("", index=totals.index, name="系統備註")
    else:
        detail_totals = (
            selected_items.groupby("月份")["金額"]
            .sum()
            .reindex(totals.index, fill_value=0)
            .rename("明細金額")
        )
        monthly_notes = (
            selected_items.groupby("月份")["系統備註"]
            .apply(lambda notes: "\n".join(dict.fromkeys(notes)))
            .reindex(totals.index, fill_value="")
            .rename("系統備註")
        )
    chart_data = pd.concat([monthly_notes, detail_totals, totals], axis=1)
    chart_data.index.name = "月份"
    return chart_data.sort_index()


def build_finance_summary_table(items, record_type):
    rows = [item for item in items if item["類型"] == record_type]
    columns = ["科目", "規格", "金額(元)"]
    if rows:
        summary = (
            pd.DataFrame(rows)
            .groupby(["科目", "規格"], as_index=False, dropna=False)["金額"]
            .sum()
            .rename(columns={"金額": "金額(元)"})
            .sort_values(["科目", "規格"])
        )
        total_amount = summary["金額(元)"].sum()
        summary.loc[len(summary)] = {
            "科目": "總金額",
            "規格": "",
            "金額(元)": total_amount,
        }
        return summary[columns]
    return pd.DataFrame(columns=columns)


def create_monthly_finance_figure(chart_data, record_type):
    total_column = f"{record_type}總計"
    detail_color, total_color = (
        ("#81c784", "#2e7d32")
        if record_type == "收入"
        else ("#e57373", "#c62828")
    )
    figure = go.Figure()
    for series, color in (
        ("明細金額", detail_color),
        (total_column, total_color),
    ):
        figure.add_trace(
            go.Bar(
                x=chart_data.index.tolist(),
                y=chart_data[series].tolist(),
                name=series,
                marker_color=color,
                hovertemplate=(
                    "月份 %{x}<br>"
                    + series
                    + "：NT$ %{y:,.0f}<extra></extra>"
                ),
            )
        )
    figure.update_layout(
        barmode="group",
        bargap=0.22,
        bargroupgap=0.08,
        template="plotly_dark",
        height=420,
        margin={"l": 16, "r": 16, "t": 24, "b": 16},
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        legend={"orientation": "h", "y": -0.22, "x": 0},
        hovermode="x unified",
        xaxis={
            "title": "開立月份（YYYY-MM）",
            "type": "category",
            "categoryorder": "array",
            "categoryarray": chart_data.index.tolist(),
        },
        yaxis={"title": "金額（元）", "rangemode": "tozero"},
    )
    return figure


def build_receipt_display_fields(receipt):
    fields = [
        ("開立時間", receipt.get("開立時間", "")),
        ("收據編號", receipt.get("收據編號", "")),
        ("信徒姓名", receipt.get("姓名", "")),
    ]
    if "地址" in receipt:
        fields.append(("地址", receipt.get("地址") or "無"))
    fields.append(("辦理項目", receipt.get("辦理項目", "")))
    if receipt.get("科目"):
        fields.append(("科目", receipt["科目"]))
    if receipt.get("規格"):
        fields.append(("規格", receipt["規格"]))
    if receipt.get("詳細內容"):
        fields.append(("詳細內容", receipt["詳細內容"]))
    amount_label = (
        "收到金額"
        if receipt.get("辦理項目") == "收入"
        else "支出金額"
    )
    fields.append(
        (amount_label, f"NT$ {int(receipt.get('收到金額', 0)):,.0f}")
    )
    if receipt.get("選項人數"):
        fields.append(("選項人數", receipt["選項人數"]))
    fields.extend(
        [
            ("系統備註", receipt.get("系統備註") or "無"),
            ("經手人", receipt.get("經手人") or "未填"),
            (
                "經手人備註",
                receipt.get("經手人備註") or receipt.get("備註") or "無",
            ),
        ]
    )
    return fields


def save_receipt_record(receipt, pdf_bytes):
    """將收據存入 Google Sheet 的收據總表"""
    if not GAS_URL:
        st.error("未設定 GAS_URL，無法儲存收據。")
        return None
    if not GAS_API_KEY:
        st.error("未設定 GAS_API_KEY，請先完成收據總表 API 金鑰設定。")
        return None
    if not RECEIPT_PDF_FOLDER_ID:
        st.error("未設定 RECEIPT_PDF_FOLDER_ID，無法儲存收據 PDF。")
        return None
    try:
        res = requests.post(
            GAS_URL,
            json={
                "action": "saveReceipt",
                "apiKey": GAS_API_KEY,
                "receipt": receipt,
                "pdfBase64": base64.b64encode(pdf_bytes).decode("ascii"),
                "receiptPdfFolderId": RECEIPT_PDF_FOLDER_ID,
            },
            timeout=30,
        )
        res.raise_for_status()
        data = res.json()
    except requests.exceptions.RequestException as e:
        st.error(f"儲存收據發生錯誤：{e}")
        return None
    except requests.exceptions.JSONDecodeError:
        st.error("儲存收據失敗：Google Apps Script 回應不是有效的 JSON。")
        return None

    if (
        not isinstance(data, dict)
        or data.get("status") != "success"
        or not isinstance(data.get("record"), dict)
    ):
        message = (
            data.get("message", "回傳格式錯誤")
            if isinstance(data, dict)
            else "回傳格式錯誤"
        )
        st.error(f"儲存收據失敗：{message}")
        return None

    st.cache_data.clear()
    return data["record"]


def create_receipt_qr(pdf_url):
    """在本機產生可開啟收據 PDF 的 QR PNG"""
    qr = qrcode.QRCode(
        version=8,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=4,
        border=4,
    )
    qr.add_data(pdf_url)
    qr.make(fit=True)
    qr_image = qr.make_image(fill_color="black", back_color="white")
    qr_buffer = BytesIO()
    qr_image.save(qr_buffer, format="PNG")
    return qr_buffer.getvalue()


def create_receipt_pdf(receipt):
    """製作上下排列的 A5 收執聯及存根聯 PDF"""
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    pdf_buffer = BytesIO()
    page_width, page_height = A5
    pdf = canvas.Canvas(pdf_buffer, pagesize=A5)
    margin = 24
    fields = build_receipt_display_fields(receipt)
    qr_image = ImageReader(
        BytesIO(create_receipt_qr(receipt["QR連結"]))
    )
    qr_size = 34 * mm

    copy_height = (page_height - margin * 2 - 12) / 2
    for copy_index, title in enumerate(("收執聯", "存根聯")):
        copy_top = page_height - margin - copy_index * (copy_height + 12)
        copy_bottom = copy_top - copy_height
        pdf.setStrokeColorRGB(0.55, 0.0, 0.0)
        pdf.rect(margin, copy_bottom, page_width - margin * 2, copy_height)
        pdf.setFillColorRGB(0.55, 0.0, 0.0)
        pdf.setFont("STSong-Light", 13)
        pdf.drawCentredString(
            page_width / 2, copy_top - 20, f"龍天宮 {title}"
        )

        text_x = margin + 10
        text_y = copy_top - 38
        max_width = page_width - margin * 2 - 20 - qr_size - 8
        pdf.drawImage(
            qr_image,
            page_width - margin - 10 - qr_size,
            copy_top - 38 - qr_size,
            width=qr_size,
            height=qr_size,
        )
        available_text_height = text_y - (copy_bottom + 62)
        pdf.setFillColorRGB(0.15, 0.15, 0.15)
        font_size = 8
        while font_size > 5.5:
            line_count = 0
            for label, value in fields:
                line = f"{label}：{value}".replace("\n", "；")
                current_line = ""
                line_count += 1
                for character in line:
                    candidate = current_line + character
                    if current_line and pdfmetrics.stringWidth(
                        candidate, "STSong-Light", font_size
                    ) > max_width:
                        line_count += 1
                        current_line = character
                    else:
                        current_line = candidate
            if line_count * (font_size + 1.5) <= available_text_height:
                break
            font_size -= 0.5
        leading = font_size + 1.5
        pdf.setFont("STSong-Light", font_size)
        for label, value in fields:
            line = f"{label}：{value}".replace("\n", "；")
            current_line = ""
            for character in line:
                candidate = current_line + character
                if current_line and pdfmetrics.stringWidth(
                    candidate, "STSong-Light", font_size
                ) > max_width:
                    pdf.drawString(text_x, text_y, current_line)
                    text_y -= leading
                    current_line = character
                else:
                    current_line = candidate
            if current_line:
                pdf.drawString(text_x, text_y, current_line)
                text_y -= leading

        signature_y = copy_bottom + 14
        pdf.drawString(text_x, signature_y + 5, "收訖/蓋章：")
        pdf.line(text_x + 52, signature_y + 3, text_x + 120, signature_y + 3)
        seal_size = 42
        seal_x = page_width - margin - 10 - seal_size
        seal_y = copy_bottom + 8
        pdf.setStrokeColorRGB(0.7, 0.08, 0.08)
        pdf.setLineWidth(2)
        pdf.rect(seal_x, seal_y, seal_size, seal_size)
        pdf.setLineWidth(0.8)
        pdf.rect(seal_x + 3, seal_y + 3, seal_size - 6, seal_size - 6)
        pdf.setFillColorRGB(0.7, 0.08, 0.08)
        pdf.setFont("STSong-Light", 9)
        pdf.drawCentredString(seal_x + seal_size / 2, seal_y + 24, "龍天宮")
        pdf.drawCentredString(seal_x + seal_size / 2, seal_y + 12, "管委會")

    pdf.setStrokeColorRGB(0.55, 0.0, 0.0)
    pdf.setDash(3, 3)
    pdf.line(margin, page_height / 2, page_width - margin, page_height / 2)
    pdf.setDash()

    pdf.save()
    return pdf_buffer.getvalue()


def render_receipt_preview(receipt, qr_bytes, receipt_type):
    qr_data_uri = (
        "data:image/png;base64,"
        + base64.b64encode(qr_bytes).decode("ascii")
    )
    details = "<div class=\"receipt-fields\">"
    details += "".join(
        "<p><b>"
        + html.escape(str(label))
        + "：</b>"
        + html.escape(str(value)).replace("\n", "<br>")
        + "</p>"
        for label, value in build_receipt_display_fields(receipt)
    )
    details += "</div>"
    st.image(
        qr_bytes,
        caption="掃描 QR code 即可開啟收執聯 PDF",
        width=160,
    )
    st.link_button("開啟收執聯 PDF", receipt["PDF連結"])
    st.components.v1.html(
        f"""
        <style>
            body {{ margin: 0; font-family: sans-serif; color: #333; }}
            .copies {{ display: grid; grid-template-rows: 1fr auto 1fr; gap: 8px; }}
            .receipt-copy {{ box-sizing: border-box; position: relative; min-height: 245px; padding: 12px 16px 76px; border: 1px solid #8B0000; background: #FFFDF0; }}
            .receipt-copy h2 {{ margin: 0 0 8px; text-align: center; color: #8B0000; font-size: 1.25em; }}
            .copy-content {{ display: flex; align-items: center; justify-content: space-between; gap: 8px; }}
            .receipt-fields {{ min-width: 0; flex: 1; }}
            .receipt-copy p {{ margin: 3px 0; font-size: .82em; line-height: 1.15; overflow-wrap: anywhere; }}
            .qr-code {{ width: 128px; height: 128px; flex: 0 0 128px; }}
            .signature {{ position: absolute; right: 16px; bottom: 10px; left: 16px; display: flex; justify-content: space-between; align-items: flex-end; font-size: .78em; }}
            .seal {{ display: flex; width: 64px; height: 64px; align-items: center; justify-content: center; border: 3px double #B22222; color: #B22222; font-size: 13px; font-weight: bold; text-align: center; }}
            .cut-line {{ border-top: 2px dashed #8B0000; color: #8B0000; font-size: .75em; text-align: center; }}
            .print-button {{ margin-top: 12px; padding: 8px 16px; border: 0; border-radius: 6px; background: #8B0000; color: white; font-size: 1em; cursor: pointer; }}
            @media print {{
                @page {{ size: A5 portrait; margin: 6mm; }}
                html, body {{ width: 100%; height: 198mm; }}
                    .copies {{ height: 198mm; grid-template-rows: minmax(0, 1fr) 4mm minmax(0, 1fr); gap: 0; break-inside: avoid; page-break-inside: avoid; }}
                .receipt-copy {{ min-height: 0; padding: 6px 8px 52px; print-color-adjust: exact; -webkit-print-color-adjust: exact; break-inside: avoid; page-break-inside: avoid; }}
                .receipt-copy h2 {{ margin-bottom: 4px; font-size: 11pt; }}
                .receipt-copy p {{ margin: 1px 0; font-size: 7.5pt; line-height: 1.1; }}
                .receipt-copy .signature {{ right: 12px; bottom: 8px; left: 12px; }}
                .receipt-copy .seal {{ width: 58px; height: 58px; }}
                .qr-code {{ width: 34mm; height: 34mm; flex-basis: 34mm; }}
                .print-button {{ display: none; }}
            }}
        </style>
        <div class="copies">
            <section class="receipt-copy">
                <h2>⛩️ 龍天宮 {html.escape(receipt_type)}收執聯</h2>
                <div class="copy-content">{details}<img class="qr-code" src="{qr_data_uri}" alt="收據 QR code"></div>
                <div class="signature"><span><b>收訖/蓋章：</b> ______________</span><span class="seal">龍天宮<br>管委會</span></div>
            </section>
            <div class="cut-line">沿虛線裁切</div>
            <section class="receipt-copy">
                <h2>⛩️ 龍天宮 {html.escape(receipt_type)}存根聯</h2>
                <div class="copy-content">{details}<img class="qr-code" src="{qr_data_uri}" alt="收據 QR code"></div>
                <div class="signature"><span><b>收訖/蓋章：</b> ______________</span><span class="seal">龍天宮<br>管委會</span></div>
            </section>
        </div>
        <button class="print-button" onclick="window.print()">🖨️ 列印收執聯/存根聯</button>
        """,
        height=660,
        scrolling=False,
    )


# -----------------------------------------------------------------------------
# 3. 右側/側邊欄選單
# -----------------------------------------------------------------------------
st.sidebar.title("⛩️ 龍天宮系統選單")
menu_option = st.sidebar.radio(
    "請選擇功能：",
    [
        "一、信徒資料",
        "二、收入收據",
        "三、支出內容",
        "四、收入與支出比較圖表",
    ],
)
submenu_option = None
if menu_option == "一、信徒資料":
    submenu_option = st.sidebar.selectbox(
        "信徒資料功能：",
        ["查詢全家人資料", "新增信徒資料"],
    )
elif menu_option == "二、收入收據":
    income_subjects = _get_option_subjects(
        fetch_receipt_options(SHEET_INCOME_CATEGORY_ID)
    )
    selected_income_subject = st.sidebar.selectbox(
        "收入科目：", income_subjects or ["無可用收入科目"]
    )
    submenu_option = selected_income_subject if income_subjects else None
elif menu_option == "三、支出內容":
    expense_subjects = _get_option_subjects(
        fetch_expense_options(SHEET_EXPENSE_CATEGORY_ID)
    )
    selected_expense_subject = st.sidebar.selectbox(
        "支出科目：", expense_subjects or ["無可用支出科目"]
    )
    submenu_option = selected_expense_subject if expense_subjects else None

if st.sidebar.button("登出系統"):
    st.session_state.authenticated = False
    st.rerun()

# -----------------------------------------------------------------------------
# 功能一：信徒資料查詢與新增
# -----------------------------------------------------------------------------
if menu_option == "一、信徒資料" and submenu_option == "查詢全家人資料":
    st.header("🔍 查詢全家人資料")
    search_name = st.text_input(
        "請輸入信徒姓名進行查詢：", key="believer_query_name"
    ).strip()
    if "data_unlocked" not in st.session_state:
        st.session_state.data_unlocked = False

    if search_name:
        if not st.session_state.data_unlocked:
            st.warning("⚠️ 檢閱詳細信徒資料需要輸入第二重密碼")
            sec_pwd = st.text_input(
                "請輸入第二重解鎖密碼：", type="password", key="sec_pwd_input"
            )
            if st.button("驗證密碼並解鎖資料"):
                if sec_pwd == st.secrets.get("DATA_PASSWORD", ""):
                    st.session_state.data_unlocked = True
                    st.success("解鎖成功！")
                    st.rerun()
                else:
                    st.error("第二重密碼錯誤！")
            st.stop()

        df = fetch_believer_data()
        if df is None:
            st.stop()

        if df.empty or "姓名" not in df.columns:
            st.warning("目前沒有信徒資料，請先至「新增信徒資料」建立相關資料。")
        else:
            name_matches = df[
                df["姓名"].astype(str).str.strip() == search_name
            ]
            if name_matches.empty:
                st.warning(
                    f"查無姓名為「{search_name}」的信徒資料，"
                    "請先至「新增信徒資料」建立相關資料。"
                )
            else:
                st.success(f"已確認信徒「{search_name}」，請查詢全家人資料。")

                with st.form("believer_family_search"):
                    phone_input = st.text_input(
                        "主要聯絡人手機（優先查詢）"
                    ).strip()
                    address_input = st.text_input(
                        "住址（沒有手機時使用）"
                    ).strip()
                    search_family = st.form_submit_button("查詢全家人資料")

                if search_family:
                    phone_column = next(
                        (
                            column
                            for column in ("手機", "電話")
                            if column in df.columns
                        ),
                        None,
                    )
                    address_column = next(
                        (
                            column
                            for column in ("住址", "地址")
                            if column in df.columns
                        ),
                        None,
                    )
                    if _normalize_believer_phone(phone_input):
                        if phone_column:
                            normalized_phones = df[phone_column].map(
                                _normalize_believer_phone
                            )
                            family_df = df[
                                normalized_phones
                                == _normalize_believer_phone(phone_input)
                            ]
                        else:
                            family_df = df.iloc[0:0]
                    elif _normalize_believer_address(address_input):
                        if address_column:
                            normalized_addresses = df[address_column].map(
                                _normalize_believer_address
                            )
                            family_df = df[
                                normalized_addresses
                                == _normalize_believer_address(address_input)
                            ]
                        else:
                            family_df = df.iloc[0:0]
                    else:
                        family_df = df.iloc[0:0]

                    if family_df.empty:
                        st.warning(
                            "找不到相同手機或住址的信徒資料，"
                            "請先至「新增信徒資料」建立相關資料。"
                        )
                    else:
                        display_columns = [
                            "住址",
                            "信士/信女",
                            "姓名",
                            "生辰年月日",
                            "生時",
                        ]
                        result_df = pd.DataFrame(index=family_df.index)
                        for column in display_columns:
                            if column == "住址" and column not in family_df:
                                source_column = "地址"
                            else:
                                source_column = column
                            result_df[column] = (
                                family_df[source_column]
                                if source_column in family_df.columns
                                else ""
                            )
                        st.success(f"共找到 {len(result_df)} 位家人資料：")
                        st.dataframe(
                            result_df,
                            hide_index=True,
                            use_container_width=True,
                        )

elif menu_option == "一、信徒資料" and submenu_option == "新增信徒資料":
    st.header("➕ 新增信徒資料")
    st.caption(
        "手機為主要聯絡人資料；若生辰或生時不詳，請填寫「未提供」。"
    )

    with st.form("add_believer_form"):
        phone = st.text_input("手機（主要聯絡人）")
        address = st.text_input("住址")
        believer_type = st.selectbox("信士/信女", ["信士", "信女"])
        name = st.text_input("姓名")
        birth_date = st.text_input(
            "生辰年月日", placeholder="例：農曆68年3月15日 或 1979-04-11"
        )
        birth_time = st.text_input(
            "生時", placeholder="例：吉時、子時（23-01）"
        )
        submit_believer = st.form_submit_button("新增並存入 Google Sheet")

    if submit_believer:
        missing_fields = [
            label
            for label, value in (
                ("手機", phone),
                ("住址", address),
                ("姓名", name),
                ("生辰年月日", birth_date),
                ("生時", birth_time),
            )
            if not value.strip()
        ]
        if missing_fields:
            st.error(f"以下欄位為必填：{'、'.join(missing_fields)}。")
        else:
            payload = {
                "手機": phone.strip(),
                "住址": address.strip(),
                "信士/信女": believer_type,
                "姓名": name.strip(),
                "生辰年月日": birth_date.strip(),
                "生時": birth_time.strip(),
            }
            result = save_believer_data(payload)
            if result:
                st.success(
                    f"成功新增資料至 Google Sheet！編號：{result.get('number', '已自動編號')}"
                )
                st.rerun()

# -----------------------------------------------------------------------------
# 功能二：各類收據開立
# -----------------------------------------------------------------------------
elif menu_option == "二、收入收據":
    st.header(
        "🧾 收入收據"
        + (f"｜{submenu_option}" if submenu_option else "")
    )

    col_l, col_r = st.columns([1, 1])

    with col_l:
        st.subheader("1. 輸入收據資料")
        r_name = st.text_input("大德姓名", key="receipt_name")

        if r_name != st.session_state.get("_receipt_lookup_name"):
            st.session_state["receipt_address"] = ""
            if r_name.strip():
                believer_df = fetch_believer_data()
                if (
                    believer_df is not None
                    and "姓名" in believer_df.columns
                ):
                    matches = believer_df[
                        believer_df["姓名"].astype(str).str.strip()
                        == r_name.strip()
                    ]
                    if not matches.empty:
                        address_column = (
                            "住址"
                            if "住址" in matches.columns
                            else "地址"
                        )
                        if address_column in matches.columns:
                            address_value = matches.iloc[0][address_column]
                            if pd.isna(address_value):
                                address_value = ""
                            st.session_state["receipt_address"] = str(
                                address_value
                            )
                        if len(matches) > 1:
                            st.info(
                                f"找到 {len(matches)} 筆同名資料，已帶出第一筆住址；"
                                "請確認或手動修改。"
                            )
            st.session_state["_receipt_lookup_name"] = r_name

        r_address = st.text_input("地址", key="receipt_address")
        st.caption("輸入完整姓名並找到資料後，地址會自動帶出，仍可手動修改。")

        receipt_options = fetch_receipt_options(SHEET_INCOME_CATEGORY_ID)
        subject_options = [
            subject
            for subject in _get_option_subjects(receipt_options)
            if _normalize_option_text(subject)
            == _normalize_option_text(submenu_option)
        ]
        receipt_items = []
        if subject_options:
            if "receipt_item_count" not in st.session_state:
                st.session_state["receipt_item_count"] = 1

            for item_index in range(st.session_state["receipt_item_count"]):
                item_key_prefix = f"income_{submenu_option}_{item_index}"
                st.markdown(f"**選項明細 {item_index + 1}**")
                item_subject = st.selectbox(
                    "科目",
                    subject_options,
                    key=f"{item_key_prefix}_subject",
                )
                matching_options = [
                    option
                    for option in receipt_options
                    if _normalize_option_text(option.get("科目"))
                    == _normalize_option_text(item_subject)
                ]
                sub_options = list(
                    dict.fromkeys(
                        str(option.get("規格", "")).strip()
                        for option in matching_options
                        if str(option.get("規格", "")).strip()
                    )
                )
                selected_specification = ""
                manual_specification = ""
                if sub_options:
                    selected_specification = st.selectbox(
                        "規格",
                        [""] + sub_options,
                        format_func=lambda value: value or "請選擇（或手動輸入）",
                        key=f"{item_key_prefix}_specification",
                    )
                if not selected_specification:
                    manual_specification = st.text_input(
                        "規格（無清單項目時手動輸入）",
                        key=f"{item_key_prefix}_manual_specification",
                    )
                effective_specification = (
                    selected_specification or manual_specification.strip()
                )

                lookup_specification = selected_specification
                if not sub_options:
                    lookup_specification = ""
                matching_prices = []
                for option in matching_options:
                    if (
                        str(option.get("規格", "")).strip()
                        != lookup_specification
                    ):
                        continue
                    try:
                        matching_prices.append(
                            parse_receipt_amount(option.get("金額"))
                        )
                    except ValueError as error:
                        st.warning(
                            f"{item_subject} {lookup_specification} 的工作表金額有誤：{error}"
                            "；請手動確認金額。"
                        )
                sheet_amount = next(
                    (amount for amount in matching_prices if amount is not None),
                    None,
                )
                amount_key = f"{item_key_prefix}_amount"
                signature_key = f"_{item_key_prefix}_price_signature"
                price_signature = (
                    f"{item_subject}\u241f{lookup_specification}"
                )
                if st.session_state.get(signature_key) != price_signature:
                    st.session_state[amount_key] = sheet_amount or 0
                    st.session_state[signature_key] = price_signature

                item_columns = st.columns(2)
                with item_columns[0]:
                    item_people = st.number_input(
                        "選項人數",
                        min_value=1,
                        value=1,
                        step=1,
                        key=f"{item_key_prefix}_people",
                    )
                with item_columns[1]:
                    item_unit_amount = st.number_input(
                        "金額（每人，元）",
                        min_value=0,
                        step=1,
                        key=amount_key,
                    )

                item_total, item_note = calculate_receipt_item(
                    item_subject,
                    effective_specification,
                    item_people,
                    item_unit_amount,
                )
                receipt_items.append(
                    {
                        "科目": item_subject,
                        "規格": effective_specification,
                        "人數": int(item_people),
                        "單價": int(item_unit_amount),
                        "金額": item_total,
                        "系統備註": item_note,
                    }
                )
                st.caption(f"此項金額：NT$ {item_total:,.0f}")

            item_buttons = st.columns(2)
            if item_buttons[0].button(
                "＋ 新增一筆科目", key="add_receipt_item"
            ):
                st.session_state["receipt_item_count"] += 1
                st.rerun()
            if (
                st.session_state["receipt_item_count"] > 1
                and item_buttons[1].button(
                    "－ 刪除最後一筆", key="remove_receipt_item"
                )
            ):
                st.session_state["receipt_item_count"] -= 1
                st.rerun()

            r_total = sum(item["金額"] for item in receipt_items)
            system_note = "\n".join(
                item["系統備註"] for item in receipt_items
            )
            st.text_area("系統備註", value=system_note, disabled=True)
            st.metric("總金額", f"NT$ {r_total:,.0f}")
        else:
            st.error(
                "「收入科目金額」工作表沒有可用科目。"
                "請確認工作表標題為「科目、規格、金額(元)」，"
                "並確認已部署最新的 Apps Script。"
            )
            r_total = 0
            system_note = ""

        handler = st.text_input("經手人", key="receipt_handler")
        handler_note = st.text_area(
            "經手人備註",
            key="receipt_handler_note",
            placeholder="可在此輸入其他備註...",
        )

        # * 2 收據金額輸入、總表永久保存及 QR code 生成
        generate_btn = st.button(
            "🧾 登記收據並準備列印",
            type="primary",
            disabled=not subject_options,
        )

    with col_r:
        st.subheader("2. 收執聯預覽/呈現")

        if generate_btn:
            if not r_name.strip():
                st.warning("請先輸入大德姓名！")
            else:
                taiwan_timezone = datetime.timezone(datetime.timedelta(hours=8))
                issued_at = datetime.datetime.now(taiwan_timezone)
                opened_at = issued_at.strftime("%Y-%m-%d %H:%M:%S")
                item_values = {
                    "科目": "\n".join(
                        item["科目"] for item in receipt_items
                    ),
                    "規格": "\n".join(
                        item["規格"] for item in receipt_items
                    ),
                    "選項人數": "\n".join(
                        str(item["人數"]) for item in receipt_items
                    ),
                }
                receipt_id = (
                    "LTG-"
                    + issued_at.strftime("%Y%m%d")
                    + "-"
                    + str(secrets.randbelow(90000) + 10000)
                )
                receipt_draft = {
                    "收據編號": receipt_id,
                    "QR連結": build_receipt_qr_url(receipt_id),
                    "開立時間": opened_at,
                    "姓名": r_name.strip(),
                    "地址": r_address.strip(),
                    "辦理項目": "收入",
                    "收到金額": r_total,
                    "類別": submenu_option,
                    **item_values,
                    "系統備註": system_note,
                    "經手人備註": handler_note.strip(),
                    "經手人": handler.strip(),
                    "備註": handler_note.strip(),
                }
                pdf_bytes = create_receipt_pdf(receipt_draft)
                receipt = save_receipt_record(receipt_draft, pdf_bytes)
                if receipt:
                    qr_bytes = create_receipt_qr(
                        receipt_draft["QR連結"]
                    )
                    st.session_state["active_receipt"] = {
                        **receipt,
                        "QR連結": receipt_draft["QR連結"],
                    }
                    st.session_state["active_receipt_qr"] = qr_bytes
                    st.success(
                        f"收據 {receipt['收據編號']} 已建立 PDF，並加入收據總表與收入表。"
                    )
        receipt = st.session_state.get("active_receipt")
        if receipt:
            qr_bytes = st.session_state.get("active_receipt_qr")
            if not qr_bytes:
                qr_bytes = create_receipt_qr(
                    receipt.get("QR連結") or receipt["PDF連結"]
                )
                st.session_state["active_receipt_qr"] = qr_bytes
            render_receipt_preview(receipt, qr_bytes, receipt_type="收入")

    st.divider()
    st.subheader("3. 收入表")
    finance_records = fetch_finance_records()
    if finance_records is not None:
        income_df = pd.DataFrame(finance_records["income"])
        income_columns = [
            "收據編號",
            "開立時間",
            "姓名",
            "地址",
            "辦理項目",
            "科目",
            "規格",
            "金額(元)",
            "選項人數",
            "系統備註",
            "經手人備註",
            "PDF連結",
            "收入日期",
            "經手人",
        ]
        if income_df.empty:
            st.info("目前尚無收入紀錄。")
        else:
            missing_columns = [
                column for column in income_columns if column not in income_df
            ]
            if missing_columns:
                st.error(
                    "收入表缺少欄位：" + "、".join(missing_columns)
                )
            else:
                st.dataframe(
                    income_df[income_columns],
                    use_container_width=True,
                    hide_index=True,
                    column_config={
                        "PDF連結": st.column_config.LinkColumn(
                            "PDF連結",
                            display_text="開啟 PDF",
                        )
                    },
                )

elif menu_option == "三、支出內容":
    st.header(
        "💸 支出內容"
        + (f"｜{submenu_option}" if submenu_option else "")
    )
    expense_options = fetch_expense_options(SHEET_EXPENSE_CATEGORY_ID)
    matching_expenses = [
        option
        for option in (expense_options or [])
        if _normalize_option_text(option.get("科目"))
        == _normalize_option_text(submenu_option)
    ]
    specifications = list(
        dict.fromkeys(
            str(option.get("規格", "")).strip()
            for option in matching_expenses
            if str(option.get("規格", "")).strip()
        )
    )

    expense_col, preview_col = st.columns([1, 1])
    with expense_col:
        st.subheader("1. 輸入支出資料")
        expense_name = st.text_input("大德姓名", key="expense_name")
        if "expense_item_count" not in st.session_state:
            st.session_state["expense_item_count"] = 1

        expense_items = []
        for item_index in range(st.session_state["expense_item_count"]):
            st.markdown(f"**支出明細 {item_index + 1}**")
            item_key_prefix = f"expense_{submenu_option}_{item_index}"
            if specifications:
                specification = st.selectbox(
                    "規格",
                    specifications,
                    key=f"{item_key_prefix}_specification",
                )
            else:
                specification = st.text_input(
                    "規格", key=f"{item_key_prefix}_manual_specification"
                )

            selected_expense = next(
                (
                    option
                    for option in matching_expenses
                    if _normalize_option_text(option.get("規格"))
                    == _normalize_option_text(specification)
                ),
                {},
            )
            try:
                suggested_amount = parse_receipt_amount(
                    selected_expense.get("金額")
                )
            except ValueError as error:
                st.warning(
                    f"{submenu_option} {specification} 的工作表預設金額有誤："
                    f"{error}請手動輸入金額。"
                )
                suggested_amount = None

            signature_key = f"_{item_key_prefix}_price_signature"
            amount_key = f"{item_key_prefix}_amount"
            price_signature = f"{submenu_option}\u241f{specification}"
            if st.session_state.get(signature_key) != price_signature:
                st.session_state[amount_key] = suggested_amount or 0
                st.session_state[signature_key] = price_signature
            detail = st.text_input(
                "詳細內容", key=f"{item_key_prefix}_detail"
            )
            item_amount = st.number_input(
                "金額（元）",
                min_value=0,
                step=1,
                key=amount_key,
            )
            item_total, item_note = calculate_expense_item(
                submenu_option,
                specification.strip(),
                detail.strip(),
                item_amount,
            )
            expense_items.append(
                {
                    "規格": specification.strip(),
                    "詳細內容": detail.strip(),
                    "金額": item_total,
                    "系統備註": item_note,
                }
            )
            st.caption(f"此項金額：NT$ {int(item_amount):,.0f}")

        item_buttons = st.columns(2)
        if item_buttons[0].button(
            "＋ 新增一筆規格", key="add_expense_item"
        ):
            st.session_state["expense_item_count"] += 1
            st.rerun()
        if (
            st.session_state["expense_item_count"] > 1
            and item_buttons[1].button(
                "－ 刪除最後一筆", key="remove_expense_item"
            )
        ):
            st.session_state["expense_item_count"] -= 1
            st.rerun()

        expense_total = sum(item["金額"] for item in expense_items)
        expense_system_note = "\n".join(
            item["系統備註"] for item in expense_items
        )
        st.text_area(
            "系統備註",
            value=expense_system_note,
            disabled=True,
            key="expense_system_note_display",
        )
        st.metric("總金額", f"NT$ {expense_total:,.0f}")
        expense_handler = st.text_input(
            "經手人", key="expense_handler"
        )
        expense_handler_note = st.text_area(
            "經手人備註", key="expense_handler_note"
        )
        save_expense = st.button(
            "🧾 登記支出並準備列印",
            type="primary",
            disabled=not expense_items or not submenu_option,
            key="save_expense_receipt",
        )

    with preview_col:
        st.subheader("2. 收執聯預覽/呈現")
        if save_expense:
            if not expense_name.strip():
                st.warning("請先輸入大德姓名。")
            elif any(not item["規格"] for item in expense_items):
                st.warning("請完成所有支出明細的規格。")
            elif any(not item["詳細內容"] for item in expense_items):
                st.warning("請完成所有支出明細的詳細內容。")
            else:
                taiwan_timezone = datetime.timezone(
                    datetime.timedelta(hours=8)
                )
                issued_at = datetime.datetime.now(taiwan_timezone)
                opened_at = issued_at.strftime("%Y-%m-%d %H:%M:%S")
                receipt_id = (
                    "LTG-EXP-"
                    + issued_at.strftime("%Y%m%d")
                    + "-"
                    + str(secrets.randbelow(90000) + 10000)
                )
                expense_draft = {
                    "收據編號": receipt_id,
                    "QR連結": build_receipt_qr_url(receipt_id),
                    "開立時間": opened_at,
                    "姓名": expense_name.strip(),
                    "辦理項目": "支出",
                    "收到金額": expense_total,
                    "科目": submenu_option,
                    "規格": "\n".join(
                        item["規格"] for item in expense_items
                    ),
                    "詳細內容": "\n".join(
                        item["詳細內容"] for item in expense_items
                    ),
                    "系統備註": expense_system_note,
                    "經手人備註": expense_handler_note.strip(),
                    "經手人": expense_handler.strip(),
                    "備註": expense_handler_note.strip(),
                }
                pdf_bytes = create_receipt_pdf(expense_draft)
                result = save_expense_record(
                    {
                        "收據編號": receipt_id,
                        "日期": opened_at[:10],
                        "開立時間": opened_at,
                        "科目": submenu_option,
                        "規格": expense_draft["規格"],
                        "詳細內容": expense_draft["詳細內容"],
                        "姓名": expense_name.strip(),
                        "金額(元)": expense_total,
                        "系統備註": expense_system_note,
                        "經手人備註": expense_handler_note.strip(),
                        "經手人": expense_handler.strip(),
                        "備註": expense_handler_note.strip(),
                    },
                    pdf_bytes,
                )
                if result:
                    qr_bytes = create_receipt_qr(
                        expense_draft["QR連結"]
                    )
                    st.session_state["active_expense_receipt"] = {
                        **expense_draft,
                        **result,
                    }
                    st.session_state["active_expense_receipt_qr"] = qr_bytes
                    st.success(
                        f"支出收據 {receipt_id} 已建立 PDF 並加入支出表。"
                    )

        active_expense = st.session_state.get("active_expense_receipt")
        if active_expense:
            qr_bytes = st.session_state.get("active_expense_receipt_qr")
            if not qr_bytes:
                qr_bytes = create_receipt_qr(
                    active_expense.get("QR連結")
                    or active_expense["PDF連結"]
                )
                st.session_state["active_expense_receipt_qr"] = qr_bytes
            render_receipt_preview(
                active_expense, qr_bytes, receipt_type="支出"
            )

    st.divider()
    st.subheader("支出紀錄")
    finance_records = fetch_finance_records()
    if finance_records is not None:
        expense_df = pd.DataFrame(finance_records["expenses"])
        if expense_df.empty:
            st.info("目前沒有支出紀錄。")
        else:
            expense_columns = [
                "收據編號",
                "開立時間",
                "姓名",
                "辦理項目",
                "科目",
                "規格",
                "金額(元)",
                "詳細內容",
                "系統備註",
                "經手人備註",
                "PDF連結",
                "支出日期",
                "經手人",
            ]
            missing_columns = [
                column
                for column in expense_columns
                if column not in expense_df
            ]
            if missing_columns:
                st.error(
                    "支出表缺少欄位：" + "、".join(missing_columns)
                )
            else:
                st.dataframe(
                    expense_df[expense_columns],
                    use_container_width=True,
                    hide_index=True,
                    column_config={
                        "PDF連結": st.column_config.LinkColumn(
                            "PDF連結",
                            display_text="開啟 PDF",
                        )
                    },
                )

elif menu_option == "四、收入與支出比較圖表":
    st.header("📊 收入與支出比較圖表")
    finance_records = fetch_finance_records()
    if finance_records is not None:
        income_df = pd.DataFrame(finance_records["income"])
        expense_df = pd.DataFrame(finance_records["expenses"])
        if income_df.empty and expense_df.empty:
            st.info("目前沒有收入或支出紀錄可供比較。")
        else:
            required_chart_columns = {
                "開立時間",
                "科目",
                "規格",
                "金額(元)",
                "系統備註",
            }
            missing_columns = sorted(
                {
                    column
                    for frame in (income_df, expense_df)
                    if not frame.empty
                    for column in required_chart_columns
                    if column not in frame.columns
                }
            )
            if missing_columns:
                st.error(
                    "收入表或支出表缺少圖表欄位："
                    + "、".join(missing_columns)
                )
            else:
                _, income_items = _finance_chart_records(income_df, "收入")
                _, expense_items = _finance_chart_records(expense_df, "支出")
                all_items = income_items + expense_items
                income_subject_options = sorted(
                    {
                        item["科目"]
                        for item in income_items
                        if item["科目"]
                    }
                )
                income_specification_options = sorted(
                    {
                        item["規格"]
                        for item in income_items
                        if item["規格"]
                    }
                )
                expense_subject_options = sorted(
                    {
                        item["科目"]
                        for item in expense_items
                        if item["科目"]
                    }
                )
                expense_specification_options = sorted(
                    {
                        item["規格"]
                        for item in expense_items
                        if item["規格"]
                    }
                )
                st.caption(
                    "月份依開立時間（YYYY-MM）彙整。各側圖表分別顯示所選科目／規格金額、"
                    "該側收支總計及系統備註。"
                )
                income_table, expense_table = st.columns(2)
                with income_table:
                    st.subheader("收入明細彙總")
                    income_summary = build_finance_summary_table(
                        all_items, "收入"
                    )
                    if income_summary.empty:
                        st.info("目前沒有收入明細。")
                    else:
                        st.dataframe(
                            income_summary,
                            use_container_width=True,
                            hide_index=True,
                        )
                with expense_table:
                    st.subheader("支出明細彙總")
                    expense_summary = build_finance_summary_table(
                        all_items, "支出"
                    )
                    if expense_summary.empty:
                        st.info("目前沒有支出明細。")
                    else:
                        st.dataframe(
                            expense_summary,
                            use_container_width=True,
                            hide_index=True,
                        )

                income_chart_column, expense_chart_column = st.columns(2)
                with income_chart_column:
                    st.subheader("收入比較")
                    selected_income_subject = st.selectbox(
                        "收入科目",
                        ["全部"] + income_subject_options,
                        key="income_chart_subject",
                    )
                    selected_income_specification = st.selectbox(
                        "收入規格",
                        ["全部"] + income_specification_options,
                        key="income_chart_specification",
                    )
                    income_chart = build_monthly_finance_panel_data(
                        income_df,
                        "收入",
                        selected_income_subject,
                        selected_income_specification,
                    )
                    if income_chart.empty:
                        st.info("目前沒有有效的開立時間與金額資料。")
                    else:
                        st.plotly_chart(
                            create_monthly_finance_figure(
                                income_chart, "收入"
                            ),
                            use_container_width=True,
                        )
                        st.dataframe(
                            income_chart.reset_index()[
                                ["月份", "系統備註", "明細金額", "收入總計"]
                            ],
                            use_container_width=True,
                            hide_index=True,
                            column_config={
                                "明細金額": st.column_config.NumberColumn(
                                    "收入明細金額", format="NT$ %.0f"
                                ),
                                "收入總計": st.column_config.NumberColumn(
                                    "收入總計", format="NT$ %.0f"
                                ),
                            },
                        )

                with expense_chart_column:
                    st.subheader("支出比較")
                    selected_expense_subject = st.selectbox(
                        "支出科目",
                        ["全部"] + expense_subject_options,
                        key="expense_chart_subject",
                    )
                    selected_expense_specification = st.selectbox(
                        "支出規格",
                        ["全部"] + expense_specification_options,
                        key="expense_chart_specification",
                    )
                    expense_chart = build_monthly_finance_panel_data(
                        expense_df,
                        "支出",
                        selected_expense_subject,
                        selected_expense_specification,
                    )
                    if expense_chart.empty:
                        st.info("目前沒有有效的開立時間與金額資料。")
                    else:
                        st.plotly_chart(
                            create_monthly_finance_figure(
                                expense_chart, "支出"
                            ),
                            use_container_width=True,
                        )
                        st.dataframe(
                            expense_chart.reset_index()[
                                ["月份", "系統備註", "明細金額", "支出總計"]
                            ],
                            use_container_width=True,
                            hide_index=True,
                            column_config={
                                "明細金額": st.column_config.NumberColumn(
                                    "支出明細金額", format="NT$ %.0f"
                                ),
                                "支出總計": st.column_config.NumberColumn(
                                    "支出總計", format="NT$ %.0f"
                                ),
                            },
                        )