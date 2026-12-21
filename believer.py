import re

import pandas as pd
import requests
import streamlit as st

GAS_URL = st.secrets.get("GAS_URL", "")


def _normalize_believer_phone(value):
    return re.sub(r"\D", "", str(value or ""))


def _normalize_believer_address(value):
    return "".join(str(value or "").split()).casefold()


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


def render_believer_page(submenu_option):
    # 功能一：信徒資料查詢與新增
    # -----------------------------------------------------------------------------
    if submenu_option == "查詢全家人資料":
        st.header("🔍 查詢全家人資料")
        if "believer_data_unlocked" not in st.session_state:
            st.session_state.believer_data_unlocked = False

        if not st.session_state.believer_data_unlocked:
            st.warning("⚠️ 檢閱詳細信徒資料需要輸入第二重密碼")
            sec_pwd = st.text_input(
                "請輸入第二重解鎖密碼：", type="password", key="sec_pwd_input"
            )
            if st.button("驗證密碼並解鎖資料"):
                if sec_pwd == st.secrets.get("DATA_PASSWORD", ""):
                    st.session_state.believer_data_unlocked = True
                    st.success("解鎖成功！")
                    st.rerun()
                else:
                    st.error("第二重密碼錯誤！")
            st.stop()

        search_name = st.text_input(
            "請輸入信徒姓名進行查詢：", key="believer_query_name"
        ).strip()
        if search_name:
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

    elif submenu_option == "新增信徒資料":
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


def run_standalone():
    st.set_page_config(
        page_title="龍天宮信徒資料", page_icon="⛩️", layout="wide"
    )
    if "authenticated" not in st.session_state:
        st.session_state.authenticated = False

    if not st.session_state.authenticated:
        st.title("⛩️ 龍天宮信徒資料查詢與新增系統- 登入")
        password = st.text_input("請輸入系統開啟密碼", type="password")
        if st.button("確認登入"):
            if password == st.secrets.get("SYSTEM_PASSWORD", ""):
                st.session_state.authenticated = True
                st.rerun()
            else:
                st.error("密碼不正確，請重新輸入。")
        st.stop()

    st.sidebar.title("⛩️ 龍天宮信徒資料")
    submenu_option = st.sidebar.radio(
        "信徒資料功能：",
        ["查詢全家人資料", "新增信徒資料"],
    )
    if st.sidebar.button("登出系統"):
        st.session_state.authenticated = False
        st.session_state.believer_data_unlocked = False
        st.rerun()

    render_believer_page(submenu_option)


if __name__ == "__main__":
    run_standalone()
