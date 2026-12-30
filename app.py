import streamlit as st
import fitz  # PyMuPDF
import re
import pandas as pd
import firebase_admin
from firebase_admin import credentials, firestore
from datetime import datetime, timedelta, timezone

st.set_page_config(page_title="한의원 스마트 CRM", layout="wide")

KST = timezone(timedelta(hours=9))

def init_firebase():
    if not firebase_admin._apps:
        key_dict = dict(st.secrets["textkey"])
        creds = credentials.Certificate(key_dict)
        firebase_admin.initialize_app(creds)
    return firestore.client()

db = init_firebase()

def parse_date(date_str):
    clean_str = date_str.replace(".", "-")
    return datetime.strptime(clean_str, "%Y-%m-%d")

def is_holiday_or_weekend(d):
    # d can be a datetime.date or datetime.datetime object
    # Check weekend (Saturday=5, Sunday=6)
    if d.weekday() >= 5:
        return True
    
    # 2026 holidays
    holidays_2026 = {
        (1, 1),    # 신정
        (2, 16), (2, 17), (2, 18),  # 설날 연휴
        (3, 1), (3, 2),  # 삼일절 + 대체공휴일
        (5, 5),    # 어린이날
        (5, 24), (5, 25),  # 부처님오신날 + 대체공휴일
        (6, 3),    # 임시공휴일 (지방선거)
        (6, 6),    # 현충일
        (8, 15), (8, 17), # 광복절 + 대체공휴일
        (9, 24), (9, 25), (9, 26),  # 추석 연휴
        (10, 3), (10, 5), # 개천절 + 대체공휴일
        (10, 9),   # 한글날
        (12, 25)   # 성탄절
    }
    
    # 2027 holidays
    holidays_2027 = {
        (1, 1),    # 신정
        (2, 6), (2, 7), (2, 8), (2, 9), # 설날 + 대체공휴일
        (3, 1),    # 삼일절
        (5, 5),    # 어린이날
        (5, 13),   # 부처님 오신날
        (6, 6),    # 현충일
        (8, 15), (8, 16), # 광복절 + 대체공휴일
        (9, 14), (9, 15), (9, 16), # 추석 연휴
        (10, 3), (10, 4), # 개천절 + 대체공휴일
        (10, 9), (10, 11), # 한글날 + 대체공휴일
        (12, 25), (12, 27) # 성탄절 + 대체공휴일
    }
    
    # Ensure checking works on date object
    if hasattr(d, "date"):
        target_date = d.date()
    else:
        target_date = d
        
    if target_date.year == 2026:
        return (target_date.month, target_date.day) in holidays_2026
    elif target_date.year == 2027:
        return (target_date.month, target_date.day) in holidays_2027
    else:
        # Fallback solar holidays
        solar_holidays = {
            (1, 1), (3, 1), (5, 5), (6, 6), (8, 15), (10, 3), (10, 9), (12, 25)
        }
        return (target_date.month, target_date.day) in solar_holidays

st.title("🏥 한의원 스마트 CRM 시스템")

tab1, tab2, tab3 = st.tabs(["📄 일일결산 PDF 업로드", "🔔 해피콜 타임라인 (5일)", "🌿 한약 처방 관리"])

# ==========================================
# 탭 1: PDF 업로드 및 최근 진료일 표시
# ==========================================
with tab1:
    # [신규 기능] DB를 검색하여 가장 최근에 입력된 진료일자를 화면 상단에 표시
    latest_visit_query = db.collection("visits").order_by("visit_date", direction=firestore.Query.DESCENDING).limit(1).get()
    if latest_visit_query:
        latest_date = latest_visit_query[0].to_dict().get("visit_date")
        st.success(f"💡 현재 시스템에 등록된 **마지막 진료일자는 [{latest_date}]** 입니다. 중복 업로드에 주의해 주세요!")
    else:
        st.info("💡 아직 등록된 진료 데이터가 없습니다.")

    st.info("한국 시간(KST) 기준으로 알림 날짜를 정확히 계산합니다.")
    uploaded_file = st.file_uploader("PDF 파일을 업로드하세요", type=['pdf'])

    if uploaded_file is not None:
        doc = fitz.open(stream=uploaded_file.read(), filetype="pdf")
        full_text = "".join([page.get_text() for page in doc])
        
        marker = "통장"
        first_idx = full_text.find(marker)
        target_text = full_text
        if first_idx != -1:
            second_idx = full_text.find(marker, first_idx + len(marker))
            if second_idx != -1:
                target_text = full_text[second_idx + len(marker):]
        
        pattern = r"(\d+)\s*([가-힣]{2,10})\s*(\d{6})\s*(\d{4}[-.]\d{2}[-.]\d{2})\s*이차로"
        matches = re.findall(pattern, target_text)
        
        if len(matches) > 0:
            data = [{"환자명": m[1], "차트번호": m[2], "진료일자": m[3].replace(".", "-")} for m in matches]
            df = pd.DataFrame(data).drop_duplicates(subset=['차트번호', '진료일자'])
            
            df['date_obj'] = df['진료일자'].apply(parse_date)
            df = df.sort_values(by='date_obj').reset_index(drop=True)
            
            st.subheader(f"📋 확인된 유효 데이터 (총 {len(df)}건)")
            st.dataframe(df[["환자명", "차트번호", "진료일자"]], use_container_width=True)
            
            if st.button("🔥 데이터 분석 및 저장 실행"):
                try:
                    new_count = 0
                    duplicates = []
                    batch = db.batch()

                    for _, row in df.iterrows():
                        visit_id = f"{row['차트번호']}_{row['진료일자'].replace('-', '')}"
                        visit_ref = db.collection("visits").document(visit_id)
                        
                        if visit_ref.get().exists:
                            duplicates.append(f"{row['환자명']}({row['진료일자']})")
                            continue
                        
                        new_count += 1
                        current_visit_obj = row['date_obj']
                        patient_ref = db.collection("patients").document(row["차트번호"])
                        doc_snap = patient_ref.get()
                        
                        stage = 0
                        if doc_snap.exists:
                            pat_data = doc_snap.to_dict()
                            last_v_str = pat_data.get("last_visit", "2000-01-01")
                            last_v_obj = parse_date(last_v_str)
                            old_next_alert = pat_data.get("next_alert_date")
                            
                            if (current_visit_obj - last_v_obj).days > 30:
                                stage = 0
                            elif old_next_alert and parse_date(old_next_alert) <= current_visit_obj:
                                stage = 1
                            else:
                                stage = pat_data.get("notification_stage", 0)
                        
                        next_date = (current_visit_obj + timedelta(days=3)).strftime("%Y-%m-%d") if stage == 0 else (current_visit_obj + timedelta(days=7)).strftime("%Y-%m-%d")

                        batch.set(patient_ref, {
                            "name": row["환자명"],
                            "chart_no": row["차트번호"],
                            "last_visit": row["진료일자"],
                            "notification_stage": stage,
                            "next_alert_date": next_date,
                            "updated_at": firestore.SERVER_TIMESTAMP
                        }, merge=True)
                        
                        batch.set(visit_ref, {
                            "chart_no": row["차트번호"],
                            "name": row["환자명"],
                            "visit_date": row["진료일자"],
                            "created_at": firestore.SERVER_TIMESTAMP
                        })

                    if new_count > 0:
                        batch.commit()
                        st.success(f"✅ {new_count}건의 데이터가 성공적으로 처리되었습니다!")
                        st.balloons()
                    if duplicates:
                        st.warning(f"⚠️ 이미 처리된 {len(duplicates)}건은 제외되었습니다.")
                
                except Exception as e:
                    st.error(f"❌ 오류: {e}")
        else:
            st.error("데이터를 찾지 못했습니다. 아래 '원본 텍스트'를 확인해주세요.")

    with st.expander("🔍 원본 텍스트 확인"):
        if 'target_text' in locals():
            st.text(target_text)

# ==========================================
# 탭 2: 콜 스케줄 보드
# ==========================================
with tab2:
    today_obj = datetime.now(KST)
    timeline_dates = [(today_obj + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(-2, 3)]
    
    st.markdown("### 📅 콜 스케줄 보드 (한국 시간 기준)")
    
    # --- call_status 데이터 로드 및 캐싱 ---
    # 성능 최적화를 위해 최근 45일간의 전화 상태 정보를 가져와 사전으로 만듭니다.
    cutoff_past_45 = (today_obj - timedelta(days=45)).strftime("%Y-%m-%d")
    call_status_ref = db.collection("call_status").where("alert_date", ">=", cutoff_past_45).stream()
    call_status_map = {}
    for doc in call_status_ref:
        call_status_map[doc.id] = doc.to_dict().get("status", 0)
        
    status_symbols = {0: "⬜", 1: "✅", 2: "🚫"}
    call_type_map = {
        "내원 해피콜": "visit_happy",
        "한약 해피콜": "herb_happy",
        "내원콜 알림": "visit_call"
    }
    call_label_map = {
        "내원 해피콜": "내원해피",
        "한약 해피콜": "한약해피",
        "내원콜 알림": "내원콜"
    }

    alerts_by_date = {date: [] for date in timeline_dates}
    past_due_alerts = [] # D-2보다 과거인 오래된 미처리 명단을 담을 별도의 바구니
    
    # 1. 기존 내원 환자 해피콜 (visits 기반)
    patients_ref = db.collection("patients").stream()
    for doc in patients_ref:
        pat = doc.to_dict()
        next_alert = pat.get("next_alert_date")
        last_visit = pat.get("last_visit")
        if not next_alert or not last_visit: continue
        
        if (today_obj.replace(tzinfo=None) - parse_date(last_visit)).days >= 30:
            db.collection("patients").document(doc.id).update({
                "next_alert_date": firestore.DELETE_FIELD,
                "notification_stage": firestore.DELETE_FIELD
            })
            continue

        alert_info = {
            "type": "내원 해피콜",
            "name": pat["name"],
            "chart_no": pat["chart_no"],
            "detail": "3일차" if pat.get("notification_stage") == 0 else "7일차",
            "date": next_alert,
            "source_id": doc.id
        }

        # 완료(1) 또는 제외(2)되지 않은 미시행(0) 건만 미처리 보관함으로 이동
        doc_id = f"{pat['chart_no']}_{next_alert}_visit_happy"
        current_status = call_status_map.get(doc_id, 0)

        if next_alert in alerts_by_date:
            alerts_by_date[next_alert].append(alert_info)
        elif next_alert < timeline_dates[0]:
            if current_status == 0:
                past_due_alerts.append(alert_info)
            
    # 2. 한약 처방 해피콜 및 내원콜 (prescriptions 기반)
    cutoff_date = (today_obj - timedelta(days=60)).strftime("%Y-%m-%d")
    pres_ref = db.collection("prescriptions").where("prescription_date", ">=", cutoff_date).stream()
    
    for doc in pres_ref:
        pres = doc.to_dict()
        h_date = pres.get("happy_call_date")
        v_date = pres.get("visit_call_date")
        name = pres.get("name")
        chart_no = pres.get("chart_no")
        days = pres.get("prescription_days", 15)
        dtype = pres.get("delivery_type", "배송")
        
        # 해피콜 추가
        if h_date:
            h_info = {
                "type": "한약 해피콜",
                "name": name,
                "chart_no": chart_no,
                "detail": f"{dtype}",
                "date": h_date,
                "source_id": doc.id
            }
            doc_id_h = f"{chart_no}_{h_date}_herb_happy"
            status_h = call_status_map.get(doc_id_h, 0)
            
            if h_date in alerts_by_date:
                alerts_by_date[h_date].append(h_info)
            elif h_date < timeline_dates[0]:
                if status_h == 0:
                    past_due_alerts.append(h_info)
                
        # 내원콜 추가
        if v_date:
            v_info = {
                "type": "내원콜 알림",
                "name": name,
                "chart_no": chart_no,
                "detail": f"{days}일분",
                "date": v_date,
                "source_id": doc.id
            }
            doc_id_v = f"{chart_no}_{v_date}_visit_call"
            status_v = call_status_map.get(doc_id_v, 0)
            
            if v_date in alerts_by_date:
                alerts_by_date[v_date].append(v_info)
            elif v_date < timeline_dates[0]:
                if status_v == 0:
                    past_due_alerts.append(v_info)

    cols = st.columns(5)
    labels = ["D-2", "D-1", "✨ TODAY ✨", "D+1", "D+2"]
    
    for idx, (col, d_str) in enumerate(zip(cols, timeline_dates)):
        with col:
            if idx == 2:
                st.markdown(f"#### 🎯 **{labels[idx]}**")
                st.info(f"**{d_str}**")
            else:
                st.markdown(f"**{labels[idx]}**")
                st.caption(d_str)
            st.markdown("---")
            for item_idx, item in enumerate(alerts_by_date[d_str]):
                c_type = call_type_map[item["type"]]
                doc_id = f"{item['chart_no']}_{item['date']}_{c_type}"
                current_status = call_status_map.get(doc_id, 0)
                symbol = status_symbols.get(current_status, "⬜")
                
                # 버튼을 통해 상태 변경
                btn_label = f"{symbol} {item['name']}\n({call_label_map[item['type']]} {item['detail']})"
                
                btn_key = f"btn_{d_str}_{doc_id}_{item.get('source_id', '')}_{item_idx}"
                if st.button(btn_label, key=btn_key, use_container_width=True):
                    next_status = (current_status + 1) % 3
                    db.collection("call_status").document(doc_id).set({
                        "chart_no": item['chart_no'],
                        "name": item['name'],
                        "alert_date": item['date'],
                        "call_type": c_type,
                        "status": next_status,
                        "updated_at": firestore.SERVER_TIMESTAMP
                    }, merge=True)
                    try:
                        st.rerun()
                    except AttributeError:
                        st.experimental_rerun()
                st.markdown("---")
    
    # 달력 아래쪽에 오래된 미완료 명단 따로 표시
    if past_due_alerts:
        # 날짜순으로 정렬
        past_due_alerts = sorted(past_due_alerts, key=lambda x: x.get('date', ''))
        with st.expander(f"🚨 미처리 콜 알림 ({len(past_due_alerts)}건)"):
            # 과거 미처리 콜 일괄 완료 처리 버튼 추가
            if st.button("🔥 오늘 이전의 모든 미시행 콜을 완료(✅) 처리하기", use_container_width=True):
                today_str = today_obj.strftime("%Y-%m-%d")
                batch = db.batch()
                count = 0
                
                # 1. 기존 내원 환자 해피콜 처리
                patients_ref = db.collection("patients").stream()
                for doc in patients_ref:
                    pat = doc.to_dict()
                    next_alert = pat.get("next_alert_date")
                    if next_alert and next_alert < today_str:
                        doc_id = f"{pat['chart_no']}_{next_alert}_visit_happy"
                        if call_status_map.get(doc_id, 0) == 0:
                            doc_ref = db.collection("call_status").document(doc_id)
                            batch.set(doc_ref, {
                                "chart_no": pat['chart_no'],
                                "name": pat['name'],
                                "alert_date": next_alert,
                                "call_type": "visit_happy",
                                "status": 1,
                                "updated_at": firestore.SERVER_TIMESTAMP
                            }, merge=True)
                            count += 1
                            if count % 400 == 0:
                                batch.commit()
                                batch = db.batch()
                                
                # 2. 한약 처방 관련 해피콜/내원콜 처리
                cutoff_date = (today_obj - timedelta(days=60)).strftime("%Y-%m-%d")
                pres_ref = db.collection("prescriptions").where("prescription_date", ">=", cutoff_date).stream()
                for doc in pres_ref:
                    pres = doc.to_dict()
                    h_date = pres.get("happy_call_date")
                    v_date = pres.get("visit_call_date")
                    name = pres.get("name")
                    chart_no = pres.get("chart_no")
                    
                    if h_date and h_date < today_str:
                        doc_id_h = f"{chart_no}_{h_date}_herb_happy"
                        if call_status_map.get(doc_id_h, 0) == 0:
                            doc_ref = db.collection("call_status").document(doc_id_h)
                            batch.set(doc_ref, {
                                "chart_no": chart_no,
                                "name": name,
                                "alert_date": h_date,
                                "call_type": "herb_happy",
                                "status": 1,
                                "updated_at": firestore.SERVER_TIMESTAMP
                            }, merge=True)
                            count += 1
                            if count % 400 == 0:
                                batch.commit()
                                batch = db.batch()
                                
                    if v_date and v_date < today_str:
                        doc_id_v = f"{chart_no}_{v_date}_visit_call"
                        if call_status_map.get(doc_id_v, 0) == 0:
                            doc_ref = db.collection("call_status").document(doc_id_v)
                            batch.set(doc_ref, {
                                "chart_no": chart_no,
                                "name": name,
                                "alert_date": v_date,
                                "call_type": "visit_call",
                                "status": 1,
                                "updated_at": firestore.SERVER_TIMESTAMP
                            }, merge=True)
                            count += 1
                            if count % 400 == 0:
                                batch.commit()
                                batch = db.batch()
                                
                if count > 0:
                    batch.commit()
                st.success(f"🎉 오늘 이전의 미시행 콜 {count}건이 모두 완료(✅) 처리되었습니다!")
                try:
                    st.rerun()
                except AttributeError:
                    st.experimental_rerun()
                    
            st.markdown("---")
            
            # 개별 버튼 리스트 출력
            for item_idx, item in enumerate(past_due_alerts):
                c_type = call_type_map[item["type"]]
                doc_id = f"{item['chart_no']}_{item['date']}_{c_type}"
                current_status = call_status_map.get(doc_id, 0)
                symbol = status_symbols.get(current_status, "⬜")
                
                # 미처리 목록용 버튼 (예정일 표시 포함)
                btn_label = f"{symbol} {item['name']} ({call_label_map[item['type']]} {item['detail']}) - 예정일: {item['date']}"
                
                past_btn_key = f"past_btn_{doc_id}_{item.get('source_id', '')}_{item_idx}"
                if st.button(btn_label, key=past_btn_key, use_container_width=True):
                    next_status = (current_status + 1) % 3
                    db.collection("call_status").document(doc_id).set({
                        "chart_no": item['chart_no'],
                        "name": item['name'],
                        "alert_date": item['date'],
                        "call_type": c_type,
                        "status": next_status,
                        "updated_at": firestore.SERVER_TIMESTAMP
                    }, merge=True)
                    try:
                        st.rerun()
                    except AttributeError:
                        st.experimental_rerun()

# ==========================================
# 탭 3: 한약 처방 관리
# ==========================================
with tab3:
    st.markdown("### 🌿 한약 처방 관리 및 현황")
    
    sub_tab1, sub_tab2 = st.tabs(["✍️ 신규 처방 등록", "📦 처방 및 수령 현황"])
    
    # --- 서브탭 1: 신규 처방 등록 ---
    with sub_tab1:
        st.subheader("📋 처방 정보 입력")
        
        # Firestore에서 기존 환자 목록 가져오기
        patients_ref = db.collection("patients").stream()
        patient_list = []
        for p in patients_ref:
            p_data = p.to_dict()
            patient_list.append({
                "chart_no": p.id,
                "name": p_data.get("name", "이름없음")
            })
            
        # 환자 선택 셀렉트박스 (기본적으로 검색 기능 내장)
        patient_options = ["직접 입력 (신규 환자)"] + [f"{p['name']} ({p['chart_no']})" for p in patient_list]
        selected_option = st.selectbox("환자 선택", patient_options)
        
        # 선택에 따라 환자 정보 입력 폼 연동
        if selected_option == "직접 입력 (신규 환자)":
            chart_no = st.text_input("차트 번호 (신규)", placeholder="예: 001234")
            patient_name = st.text_input("환자 이름 (신규)", placeholder="예: 홍길동")
        else:
            match = re.search(r"\(([^)]+)\)$", selected_option)
            if match:
                chart_no = match.group(1)
                patient_name = selected_option.split(" (")[0]
            else:
                chart_no = ""
                patient_name = ""
            st.info(f"선택된 환자: **{patient_name}** (차트번호: {chart_no})")
            
        with st.form("prescription_form", clear_on_submit=True):
            col1, col2 = st.columns(2)
            with col1:
                prescription_days = st.number_input("처방일수 (일분)", min_value=1, value=15, step=1)
                prescription_date = st.date_input("처방일자", value=datetime.now(KST).date())
            with col2:
                delivery_type = st.selectbox("수령 방법", ["배송", "내원수령"])
            
            submit_btn = st.form_submit_button("🌿 처방 등록 실행")
            
            if submit_btn:
                if not chart_no or not patient_name:
                    st.error("❌ 환자 이름과 차트 번호를 입력하거나 선택해 주세요.")
                else:
                    try:
                        pres_date_obj = prescription_date
                        
                        # 해피콜 날짜 계산
                        if delivery_type == "배송":
                            happy_date_obj = pres_date_obj + timedelta(days=3)
                        else:
                            happy_date_obj = pres_date_obj + timedelta(days=2)
                            
                        # 내원콜 날짜 계산
                        end_date_obj = pres_date_obj + timedelta(days=int(prescription_days))
                        visit_date_obj = end_date_obj - timedelta(days=3)
                        while is_holiday_or_weekend(visit_date_obj):
                            visit_date_obj -= timedelta(days=1)
                            
                        # 신규 환자인 경우 patients 컬렉션에도 기본 데이터 추가/업데이트
                        if selected_option == "직접 입력 (신규 환자)":
                            db.collection("patients").document(chart_no).set({
                                "name": patient_name,
                                "chart_no": chart_no,
                                "last_visit": pres_date_obj.strftime("%Y-%m-%d"),
                                "updated_at": firestore.SERVER_TIMESTAMP
                            }, merge=True)
                            
                        # 처방 데이터 구성
                        new_pres = {
                            "chart_no": chart_no,
                            "name": patient_name,
                            "prescription_date": pres_date_obj.strftime("%Y-%m-%d"),
                            "prescription_days": int(prescription_days),
                            "delivery_type": delivery_type,
                            "happy_call_date": happy_date_obj.strftime("%Y-%m-%d"),
                            "visit_call_date": visit_date_obj.strftime("%Y-%m-%d"),
                            "created_at": firestore.SERVER_TIMESTAMP
                        }
                        
                        db.collection("prescriptions").add(new_pres)
                        st.success(f"✅ {patient_name} 환자의 {prescription_days}일분 처방({delivery_type})이 성공적으로 등록되었습니다!")
                        try:
                            st.rerun()
                        except AttributeError:
                            st.experimental_rerun()
                    except Exception as e:
                        st.error(f"❌ 저장 중 오류가 발생했습니다: {e}")

    # --- 서브탭 2: 처방 및 수령 현황 ---
    with sub_tab2:
        st.subheader("📦 실시간 처방 및 수령 현황")
        
        # Firestore에서 모든 처방 목록 조회 (최신 처방일 순)
        try:
            pres_ref = db.collection("prescriptions").order_by("prescription_date", direction=firestore.Query.DESCENDING).stream()
            pres_list = []
            for p in pres_ref:
                p_data = p.to_dict()
                p_data["id"] = p.id
                pres_list.append(p_data)
        except Exception as e:
            st.error(f"처방 데이터를 불러오는 중 오류 발생: {e}")
            pres_list = []
            
        if not pres_list:
            st.info("💡 등록된 처방 내역이 없습니다.")
        else:
            # 중복 처방 감지 (같은 차트번호 + 처방일자 또는 같은 차트번호 + 해피콜 예정일)
            pres_date_counts = {}
            happy_date_counts = {}
            for item_p in pres_list:
                k_pres = (item_p.get("chart_no"), item_p.get("prescription_date"))
                k_happy = (item_p.get("chart_no"), item_p.get("happy_call_date"))
                pres_date_counts[k_pres] = pres_date_counts.get(k_pres, 0) + 1
                if item_p.get("happy_call_date"):
                    happy_date_counts[k_happy] = happy_date_counts.get(k_happy, 0) + 1

            dup_ids = {
                item_p["id"]
                for item_p in pres_list
                if pres_date_counts.get((item_p.get("chart_no"), item_p.get("prescription_date")), 0) > 1
                or (item_p.get("happy_call_date") and happy_date_counts.get((item_p.get("chart_no"), item_p.get("happy_call_date")), 0) > 1)
            }
            if dup_ids:
                st.warning(f"⚠️ 중복 입력이 의심되는 처방 내역이 {len(dup_ids)}건 있습니다. 아래 목록에서 **[중복]** 표시된 항목을 열어 수정하거나 삭제해 주세요.")

            # 검색 및 필터링
            col_f1, col_f2 = st.columns(2)
            with col_f1:
                search_query = st.text_input("🔍 환자명 검색", value="", key="pres_search")
            with col_f2:
                delivery_filter = st.selectbox("📦 수령 방법 필터", ["전체", "배송", "내원수령"], key="pres_delivery_filter")
                
            filtered_pres = pres_list
            if search_query:
                filtered_pres = [
                    p for p in filtered_pres 
                    if search_query.lower() in str(p.get("name") or "").lower() or search_query.lower() in str(p.get("chart_no") or "").lower()
                ]
            if delivery_filter != "전체":
                filtered_pres = [p for p in filtered_pres if p.get("delivery_type") == delivery_filter]
            if dup_ids and st.checkbox("⚠️ 중복 입력된 처방만 보기", value=False, key="pres_only_dup"):
                filtered_pres = [p for p in filtered_pres if p["id"] in dup_ids]
                
            st.write(f"검색 결과: 총 {len(filtered_pres)}건")
            
            for p in filtered_pres:
                delivery_emoji = "🚚" if p.get("delivery_type") == "배송" else "🏥"
                
                # 아코디언 제목
                dup_badge = "⚠️ [중복] " if p["id"] in dup_ids else ""
                expander_title = f"{dup_badge}{delivery_emoji} {p.get('prescription_date')} | {p.get('name')} ({p.get('chart_no')}) - {p.get('prescription_days', 15)}일분 | 수령방법: {p.get('delivery_type')}"
                
                with st.expander(expander_title):
                    col_d1, col_d2 = st.columns(2)
                    with col_d1:
                        st.markdown(f"**환자명:** {p.get('name')} (차트번호: {p.get('chart_no')})")
                        st.markdown(f"**처방일자:** {p.get('prescription_date')}")
                        st.markdown(f"**처방일수:** {p.get('prescription_days')}일분")
                    with col_d2:
                        st.markdown(f"**수령 방법:** {p.get('delivery_type')}")
                        st.markdown(f"**해피콜 예정일:** {p.get('happy_call_date')}")
                        st.markdown(f"**내원콜 예정일:** {p.get('visit_call_date')}")
                        
                    st.markdown("---")
                    st.markdown("##### ⚙️ 처방 정보 수정 / 삭제")

                    col_p1, col_p2 = st.columns(2)
                    with col_p1:
                        new_name = st.text_input(
                            "환자명 변경",
                            value=str(p.get("name") or ""),
                            key=f"name_input_{p['id']}"
                        )
                    with col_p2:
                        new_chart_no = st.text_input(
                            "차트번호 변경",
                            value=str(p.get("chart_no") or ""),
                            key=f"chart_input_{p['id']}"
                        )
                    
                    col_e1, col_e2, col_e3 = st.columns(3)
                    with col_e1:
                        new_delivery = st.selectbox(
                            "수령 방법 변경", 
                            ["배송", "내원수령"], 
                            index=["배송", "내원수령"].index(p.get("delivery_type", "배송")) if p.get("delivery_type", "배송") in ["배송", "내원수령"] else 0, 
                            key=f"delivery_select_{p['id']}"
                        )
                    with col_e2:
                        new_days = st.number_input(
                            "처방일수 변경", 
                            min_value=1, 
                            value=max(1, int(p.get("prescription_days") or 15)), 
                            key=f"days_select_{p['id']}"
                        )
                    with col_e3:
                        new_date_val = st.date_input(
                            "처방일자 변경", 
                            value=parse_date(p.get("prescription_date")).date() if p.get("prescription_date") else datetime.now(KST).date(), 
                            key=f"date_select_{p['id']}"
                        )
                        
                    col_b1, col_b2 = st.columns([3, 1])
                    with col_b1:
                        save_clicked = st.button("💾 처방 정보 수정 저장", key=f"save_btn_{p['id']}", type="primary", use_container_width=True)
                    with col_b2:
                        delete_clicked = st.button("🗑️ 처방 삭제", key=f"delete_btn_{p['id']}", use_container_width=True)

                    if save_clicked:
                        if not new_name.strip() or not new_chart_no.strip():
                            st.error("❌ 환자명과 차트번호는 비워둘 수 없습니다.")
                            st.stop()
                        try:
                            # 날짜 정보 재계산
                            if new_delivery == "배송":
                                new_happy_date = new_date_val + timedelta(days=3)
                            else:
                                new_happy_date = new_date_val + timedelta(days=2)
                                
                            new_end_date = new_date_val + timedelta(days=int(new_days))
                            new_visit_date = new_end_date - timedelta(days=3)
                            while is_holiday_or_weekend(new_visit_date):
                                new_visit_date -= timedelta(days=1)
                                
                            db.collection("prescriptions").document(p["id"]).update({
                                "name": new_name.strip(),
                                "chart_no": new_chart_no.strip(),
                                "delivery_type": new_delivery,
                                "prescription_days": int(new_days),
                                "prescription_date": new_date_val.strftime("%Y-%m-%d"),
                                "happy_call_date": new_happy_date.strftime("%Y-%m-%d"),
                                "visit_call_date": new_visit_date.strftime("%Y-%m-%d")
                            })
                            st.success("처방 정보 및 알림 일정이 성공적으로 업데이트되었습니다!")
                            try:
                                st.rerun()
                            except AttributeError:
                                st.experimental_rerun()
                        except Exception as e:
                            st.error(f"수정 저장 중 오류 발생: {e}")

                    if delete_clicked:
                        try:
                            db.collection("prescriptions").document(p["id"]).delete()
                            st.success("처방 내역이 삭제되었습니다.")
                            try:
                                st.rerun()
                            except AttributeError:
                                st.experimental_rerun()
                        except Exception as e:
                            st.error(f"삭제 중 오류 발생: {e}")