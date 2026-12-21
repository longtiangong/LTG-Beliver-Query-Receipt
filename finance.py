import datetime
import secrets

import pandas as pd
import streamlit as st

from app import (
    SHEET_EXPENSE_CATEGORY_ID,
    _finance_chart_records,
    _get_option_subjects,
    _normalize_option_text,
    build_finance_summary_table,
    build_monthly_finance_panel_data,
    build_receipt_qr_url,
    calculate_expense_item,
    calculate_receipt_item,
    create_monthly_finance_figure,
    create_receipt_pdf,
    create_receipt_qr,
    fetch_expense_options,
    fetch_finance_records,
    fetch_believer_data,
    parse_receipt_amount,
    render_receipt_preview,
    save_expense_record,
    save_receipt_record,
)


def render_finance_page(menu_option, submenu_option, income_receipt_options):
    # 功能二：各類收據開立
    # -----------------------------------------------------------------------------
    if menu_option == "二、收入收據":
        st.header("🧾 收入收據")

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

            receipt_options = income_receipt_options
            subject_options = _get_option_subjects(receipt_options)
            receipt_items = []
            if subject_options:
                if "receipt_item_count" not in st.session_state:
                    st.session_state["receipt_item_count"] = 1

                for item_index in range(st.session_state["receipt_item_count"]):
                    item_key_prefix = f"income_{item_index}"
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
                    "＋ 新增一筆選項明細", key="add_receipt_item"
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
                        "類別": "、".join(
                            dict.fromkeys(item["科目"] for item in receipt_items)
                        ),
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
