import base64
import html
import re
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

# -----------------------------------------------------------------------------
# 共用 API 與收據工具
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


def run_app():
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

    st.sidebar.title("⛩️ 龍天宮系統選單")
    menu_option = st.sidebar.radio(
        "請選擇功能：",
        [
            "一、信徒資料",
            "二、收入內容",
            "三、支出內容",
            "四、收入與支出比較圖表",
        ],
    )
    submenu_option = None
    income_receipt_options = None
    if menu_option == "一、信徒資料":
        submenu_option = st.sidebar.selectbox(
            "信徒資料功能：",
            ["查詢全家人資料", "新增信徒資料"],
        )
    elif menu_option == "二、收入內容":
        income_receipt_options = fetch_receipt_options(SHEET_INCOME_CATEGORY_ID)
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

    if menu_option == "一、信徒資料":
        from believer import render_believer_page

        render_believer_page(submenu_option)
    else:
        from finance import render_finance_page

        render_finance_page(menu_option, submenu_option, income_receipt_options)


if __name__ == "__main__":
    run_app()
