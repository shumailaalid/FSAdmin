import streamlit as st
import pandas as pd
from datetime import date
import io, os, calendar
from xml.sax.saxutils import escape
from reportlab.lib.pagesizes import letter
from reportlab.platypus import (SimpleDocTemplate, Table, TableStyle,
                                 Paragraph, Spacer, Image)
from reportlab.lib import colors
from reportlab.lib.colors import Color
lavender = Color(184/255, 148/255, 245/255) 
from reportlab.lib.colors import purple, white,black
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle

# ---------- Streamlit page ----------
st.set_page_config(page_title="CPAP EOB Calculator", layout="wide")

# ---------- Sidebar ----------
st.sidebar.title("Insurance Parameters")
eff_date        = st.sidebar.date_input("Insurance Effective Date", value=date(2024, 1, 1))
deductible_total= st.sidebar.number_input("Deductible Total", 0.0, value=0.0, step=1.0)
deductible_met  = st.sidebar.number_input("Deductible Already Met", 0.0, value=0.0, step=1.0)
oop_max         = st.sidebar.number_input("OOP Max", 0.0, value=4000.0, step=1.0)
oop_met         = st.sidebar.number_input("OOP Already Met", 0.0, value=0.0, step=1.0)
coinsurance_rate= st.sidebar.number_input("Coinsurance %", 0.0, 100.0, 20.0, step=1.0) / 100
reset_date      = st.sidebar.date_input("Deductible Resets On", value=date(2026, 1, 1))

# ---------- Fee schedule (updated defaults) ----------
fee_schedule = [
    # one‑time supplies
    {"code": "A7030", "charge": 142.03, "type": "one-time", "desc": "Full Face Mask"},
    {"code": "A7031", "charge": 53.03,  "type": "one-time", "desc": "Full Face Cushion"},
    {"code": "A7035", "charge": 27.22,  "type": "one-time", "desc": "HEADGEAR"},
    {"code": "A7036", "charge": 7.80,   "type": "one-time", "desc": "CHINSTRAP"},
    {"code": "A4604", "charge": 31.87,  "type": "one-time", "desc": "HEATED TUBING"},
    {"code": "A7038", "charge": 7.38,   "type": "one-time", "desc": "CPAP FILTER (2 Included)"},
    # monthly rentals (10‑month capped)
    {"code": "E0601", "charge": 73.18, "type": "monthly", "months": 10, "desc": "CPAP Device Rental"},
    {"code": "E0562", "charge": 22.38, "type": "monthly", "months": 10, "desc": "Humidifier Rental"},
]

# ---------- Helper ----------
def apply_cost_share(amount, ded_rem, oop_rem):
    patient = insurance = 0.0
    if ded_rem > 0:
        d = min(amount, ded_rem)
        patient += d; ded_rem -= d; amount -= d
    if amount > 0:
        if oop_rem > 0:
            coins_pat = min(amount * coinsurance_rate, oop_rem)
            patient += coins_pat
            insurance = amount - coins_pat
            oop_rem -= coins_pat
        else:
            insurance = amount
    return round(patient,2), round(insurance,2), ded_rem, oop_rem

# ---------- Build input rows ----------
setup_rows=[]
for item in fee_schedule:
    default_desc = item["desc"] if item["type"]=="one-time" else f"{item['desc']} (1st Month)"
    setup_rows.append({"Code": item["code"], "Description": default_desc, "Price": round(item["charge"],2)})
df_setup_orig=pd.DataFrame(setup_rows)

# Codes that can be swapped from a dropdown: code -> (description, price)
code_choices = {
    "A7030": {"A7030": ("Full Face Mask (1-time)", 142.03),
              "A7034": ("Nasal Mask (1-time)", 88.66)},
    "A7031": {"A7031": ("Full Face Cushion (1-time)", 53.03),
              "A7032": ("Nasal Cushion (1-time)", 30.40),
              "A7033": ("Nasal Pillow Cushion (1-time)", 22.53)},
    "A4604": {"A4604": ("HEATED TUBING (1-time)", 31.87),
              "A7037": ("TUBING (1-time)", 25.52)},
    "E0601": {"E0601": ("CPAP Device Rental (1st Month)", 73.18),
              "E0470": ("BiPAP (1-time)", 185.52)},
}

# Every supply code, for the headgear/chinstrap/filter rows and the "add item" row
supply_codes = {}
for item in fee_schedule:
    if item["type"]=="one-time":
        supply_codes.update(code_choices.get(item["code"], {item["code"]: (item["desc"], item["charge"])}))
rental_codes = ["E0601","E0470","E0562"]
SELECT, OTHER = "Select Code", "Other (type it)"
add_choices = {**supply_codes, "A7046": ("Water Chamber (1-time)", 0.0)}   # no set price: enter it when adding

# Which rows are showing: default rows are 0,1,2..., added rows are "new1","new2"...
ss = st.session_state
if "default_rows" not in ss: ss["default_rows"] = list(df_setup_orig.index)
if "added_rows"   not in ss: ss["added_rows"]   = []
if "added_count"  not in ss: ss["added_count"]  = 0
if "added_start"  not in ss: ss["added_start"]  = {}   # what each added row was added with
if "add_message"  not in ss: ss["add_message"]  = ""
if "typing_code"  not in ss: ss["typing_code"]  = False

def code_changed(row_id, choices):
    """A new code was picked: load its description and price."""
    ss[f"desc_{row_id}"], ss[f"price_{row_id}"] = choices[ss[f"code_{row_id}"]]

def delete_row(row_id):
    ss["default_rows"] = [x for x in ss["default_rows"] if x != row_id]
    ss["added_rows"]   = [x for x in ss["added_rows"] if x != row_id]

def new_row_code():
    """Code in the bottom row, picked from the list or typed in."""
    code = ss["othercode_entry"].strip().upper() if ss["typing_code"] else ss["code_entry"]
    return "" if code == SELECT else code

def clear_new_row():
    ss["typing_code"] = False
    ss["code_entry"], ss["othercode_entry"], ss["desc_entry"] = SELECT, "", ""
    ss["qty_entry"], ss["price_entry"] = 1, 0.0

def new_code_changed():
    """Known code picked or typed in the bottom row: fill in its description and price."""
    if ss["code_entry"] == OTHER: ss["typing_code"] = True   # swap the list for a text box
    code = new_row_code()
    if code in add_choices:
        ss["desc_entry"], ss["price_entry"] = add_choices[code]

def add_row():
    code = new_row_code()
    desc = ss["desc_entry"].strip()
    if code in rental_codes:
        ss["add_message"] = "Rentals can't be added here. Use Restore Default Items to bring them back."
    elif not code and not desc:
        ss["add_message"] = "Choose a code or enter a description first."
    elif ss["price_entry"] <= 0:
        ss["add_message"] = "Enter a price for this item first."
    else:
        ss["added_count"] += 1
        row_id = f"new{ss['added_count']}"
        ss["added_start"][row_id] = (code, desc, ss["price_entry"])
        ss[f"code_{row_id}"], ss[f"desc_{row_id}"] = code, desc
        ss[f"qty_{row_id}"], ss[f"price_{row_id}"] = ss["qty_entry"], ss["price_entry"]
        ss["added_rows"] = ss["added_rows"] + [row_id]
        ss["add_message"] = ""
        clear_new_row()

def restore_defaults():
    ss["default_rows"] = list(df_setup_orig.index)

# Look of the setup table
st.markdown("""<style>
.setup-head {background:#dce8fb; color:#0b1550; font-weight:700; padding:10px 12px; border-radius:6px; white-space:nowrap;}
.setup-total {background:#dce8fb; color:#0b2a86; font-weight:700; text-align:center; border:1px solid #bcd3f7;
              border-radius:8px; height:40px; line-height:38px;}
.setup-sum {font-size:24px; font-weight:700;}
.setup-sum span {color:#1450c8;}
[class*="st-key-delete_"] button {background:#fde8e8; border:1px solid #f3b4b4; color:#c81e1e; width:100%;}
[class*="st-key-delete_"] button:hover {background:#fbd0d0; border-color:#c81e1e; color:#c81e1e;}
.st-key-add_item button {background:#0b46b8; border:1px solid #0b46b8; color:#ffffff; width:100%; padding-left:4px; padding-right:4px;}
.st-key-add_item button:hover {background:#08368f; color:#ffffff;}
.st-key-add_item button p {white-space:nowrap; font-weight:700;}
</style>""", unsafe_allow_html=True)
trash = ":material/delete:" if hasattr(st, "pills") else "🗑️"   # red icon needs a recent Streamlit

# Quantity and Price must stay wide: Streamlit hides the - / + buttons in narrow boxes
row_widths = [1.2, 2.3, 1.6, 1.6, 1.1, 0.9]

def show_total(col, amount):
    col.markdown(f'<div class="setup-total">&#36;{amount:,.2f}</div>', unsafe_allow_html=True)

with st.expander("🛠️ Setup Charges (Click to Expand)", expanded=False):
    st.header("Setup Charges Breakdown")
    for c,label in zip(st.columns(row_widths), ["Code","Description","Quantity","Price (&#36;)","Item Total (&#36;)","Action"]):
        c.markdown(f'<div class="setup-head">{label}</div>', unsafe_allow_html=True)
    rows, row_ids = [], []
    for idx in ss["default_rows"] + ss["added_rows"]:
        if idx in ss["added_rows"]:
            first_code, first_desc, first_price = ss["added_start"][idx]
            choices = {**add_choices, first_code: (first_desc, first_price)}
        else:
            first = df_setup_orig.loc[idx]
            first_code = first["Code"]
            choices = code_choices.get(first_code)
            if choices is None:
                own = {first_code: (first["Description"], float(first["Price"]))}
                choices = own if first_code in rental_codes else {**own, **supply_codes}
            first_desc, first_price = choices[first_code]
        # starting values, only set the first time a row appears
        for name,val in [("code",first_code),("desc",first_desc),("qty",1),("price",float(first_price))]:
            if f"{name}_{idx}" not in ss: ss[f"{name}_{idx}"] = val

        c1,c2,c_qty,c3,c_tot,c_del = st.columns(row_widths)
        code = c1.selectbox("Code", list(choices), key=f"code_{idx}", label_visibility="collapsed",
                            on_change=code_changed, args=(idx, choices))
        desc = c2.text_input("Description", key=f"desc_{idx}", label_visibility="collapsed")
        qty  = c_qty.number_input("Quantity", min_value=1, step=1, key=f"qty_{idx}", label_visibility="collapsed")
        price= c3.number_input("Price ($)", min_value=0.0, step=0.01, key=f"price_{idx}", label_visibility="collapsed")
        total= round(qty*price, 2)   # item total = quantity x unit price
        show_total(c_tot, total)
        c_del.button(trash, key=f"delete_{idx}", help="Remove this item", on_click=delete_row, args=(idx,))
        row_ids.append(idx)
        rows.append([code, desc, qty, price, total])

    # bottom row: fill in and press Add (not counted until added)
    for name,val in [("code",SELECT),("othercode",""),("desc",""),("qty",1),("price",0.0)]:
        if f"{name}_entry" not in ss: ss[f"{name}_entry"] = val
    c1,c2,c_qty,c3,c_tot,c_add = st.columns(row_widths)
    if ss["typing_code"]:
        c1.text_input("Code", key="othercode_entry", label_visibility="collapsed", placeholder="Type code",
                      on_change=new_code_changed)
    else:
        c1.selectbox("Code", [SELECT]+list(add_choices)+[OTHER], key="code_entry", label_visibility="collapsed",
                     on_change=new_code_changed)
    new_desc  = c2.text_input("Description", key="desc_entry", label_visibility="collapsed",
                              placeholder="Enter Description (e.g. Water Chamber)")
    new_qty   = c_qty.number_input("Quantity", min_value=1, step=1, key="qty_entry", label_visibility="collapsed")
    new_price = c3.number_input("Price ($)", min_value=0.0, step=0.01, key="price_entry", label_visibility="collapsed")
    show_total(c_tot, round(new_qty*new_price, 2))
    c_add.button("+ Add", key="add_item", on_click=add_row)
    if ss["add_message"]:
        st.warning(ss["add_message"])
        ss["add_message"] = ""
    elif new_desc.strip() or new_price > 0:
        st.caption("The item in the bottom row isn't counted until you press + Add.")

    if len(ss["default_rows"]) < len(df_setup_orig):
        st.button("↩️ Restore Default Items", key="restore_items", on_click=restore_defaults)
    df_setup = pd.DataFrame(rows, index=row_ids, columns=["Code","Description","Quantity","Price","Total"])
    st.markdown(f'<div class="setup-sum">Setup Total: <span>&#36;{df_setup["Total"].sum():,.2f}</span></div>', unsafe_allow_html=True)

col1,col2=st.columns([3,1], gap="large")

# ---------- Cost‑share for Table 1 ----------
ded_rem = max(deductible_total - deductible_met,0.0)
oop_rem = max(oop_max - oop_met,0.0)
setupprice = 0 
setup_breakdown=[]
first_month_patient=first_month_insurance=0.0
for _, r in df_setup.iterrows():
    pat, ins, ded_rem, oop_rem = apply_cost_share(r["Total"], ded_rem, oop_rem)
    
    setup_breakdown.append({"Code":r["Code"],"Description":r["Description"],"Quantity":r["Quantity"],
                            "Allowed":r["Total"],"Patient Pays":pat,"Insurance Pays":ins})
    if "(1st Month)" in r["Description"]:
        first_month_patient  += pat
        
        first_month_insurance+= ins
        
df_share = pd.DataFrame(setup_breakdown, columns=["Code","Description","Quantity","Allowed","Patient Pays","Insurance Pays"])

with col1:
    st.header("Cost‑share (Table 1 results)")
    st.dataframe(df_share, hide_index=True, use_container_width=True)

# ---------- Monthly schedule ----------
# only rentals still in the setup list are billed monthly
rentals        = [(n,i) for n,i in enumerate(fee_schedule) if i["type"]=="monthly" and n in row_ids]
has_rental     = len(rentals) > 0
monthly_charge = sum(i["charge"]*df_setup.loc[n,"Quantity"] for n,i in rentals)
max_months     = max(i["months"]  for i in fee_schedule if i["type"]=="monthly")
schedule=[{"Month":calendar.month_name[eff_date.month],
           "Patient Pays":round(first_month_patient,2),
           "Insurance Pays":round(first_month_insurance,2)}]
year_ded_rem, year_oop_rem = ded_rem, oop_rem
for m in range(2,max_months+1):
    idx=(eff_date.month+m-2)%12+1
    if idx==reset_date.month:
        year_ded_rem = deductible_total
        year_oop_rem = oop_max
    pat,ins,year_ded_rem,year_oop_rem = apply_cost_share(monthly_charge, year_ded_rem, year_oop_rem)
    schedule.append({"Month":calendar.month_name[idx],"Patient Pays":pat,"Insurance Pays":ins})
if not has_rental: schedule=[]   # resupply only: no monthly payments
df_schedule = pd.DataFrame(schedule, columns=["Month","Patient Pays","Insurance Pays"])

if has_rental:
    with col1:
        st.header("Monthly Rental Schedule (Months 1‑10)")
        st.dataframe(df_schedule, hide_index=True, use_container_width=True)

# ---------- Totals ----------
total_patient   = df_share["Patient Pays"].sum() + df_schedule["Patient Pays"].iloc[1:].sum()
total_insurance = df_share["Insurance Pays"].sum() + df_schedule["Insurance Pays"].iloc[1:].sum()
supply_total    = df_setup["Total"].sum() - monthly_charge  # one‑time supplies total
total_upfront   = supply_total + monthly_charge*max_months

with col2:
    st.header("Estimated Totals")
    st.markdown(f"- **Total Paid by Patient:** ${total_patient:.2f}")
    st.markdown(f"- **Total Paid by Insurance:** ${total_insurance:.2f}")
    st.markdown(f"- **Total if Patient Pays All Upfront:** ${total_upfront:.2f}")
    st.markdown(f"- **Grand Total (Combined):** ${total_upfront:.2f}")

# ---------- PDF generation ----------
styles = getSampleStyleSheet()
heading_style = ParagraphStyle(
    'full_width_heading',
    parent=styles['Normal'],
    fontSize=10,
    textColor=white,
    backColor=lavender,
    leading=12,
    alignment=0,  # center align
    spaceAfter=6,
    spaceBefore=6,
    leftIndent=4,
    rightIndent=0,
    borderPadding=4,
)

if col2.button("Generate PDF Report"):
    buf=io.BytesIO()
    doc=SimpleDocTemplate(buf,pagesize=letter,
                          leftMargin=20,rightMargin=20,topMargin=10,bottomMargin=10)
    styles=getSampleStyleSheet()
    body=ParagraphStyle('body',parent=styles['BodyText'],fontSize=8,leading=10)
    tbl_style = TableStyle([
    ('GRID', (0, 0), (-1, -1), 0.5, black),
    ('BACKGROUND', (0, 0), (-1, 0), lavender),
    ('TEXTCOLOR', (0, 0), (-1, 0), white),
    ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
    ('FONTSIZE', (0, 0), (-1, -1), 10),
    ('LEFTPADDING', (0, 0), (-1, -1), 4),
    ('RIGHTPADDING', (0, 0), (-1, -1), 4),
    
    ])
    el=[]
    logo_filename = "SFlogo.PNG"
    # either relative to this script:
        
    logo_path = os.path.join(os.path.dirname(__file__), logo_filename)
        # or simpler, relative to the app’s cwd:
        # logo_path = os.path.join(os.getcwd(), logo_filename)

    st.write("Logo path:", logo_path, "Exists?", os.path.isfile(logo_path))

    if os.path.isfile(logo_path):
        with open(logo_path, "rb") as f:
            el.append(Image(io.BytesIO(f.read()), width=420, height=60))
    else:
        st.error(f"⚠️ Could not find {logo_filename} at {logo_path}")
##    logo=os.path.join(os.path.dirname(__file__),"SFlogo.png")
##    if os.path.isfile(logo):
##        with open(logo,"rb") as f:
##            el.append(Image(io.BytesIO(f.read()),width=420,height=60))
    el.append(Spacer(1,6))
    el.append(Paragraph(f"Patient Name: _______________________   DOB: __________      Date: {date.today():%m/%d/%Y}",styles['Heading4']))
    el.append(Spacer(1,6))
    el.append(Paragraph("1) Total Due Now (Supplies + First Month)" if has_rental else "1) Total Due Now (Supplies)", heading_style))
    cell=ParagraphStyle('cell',parent=styles['Normal'],fontSize=10,leading=12)  # wraps long text
    data1=[["CPT","Description","Qty","Allowed","Patient","Insurance"]]+[
        [Paragraph(escape(r["Code"]),cell),Paragraph(escape(r["Description"]),cell),r["Quantity"],f"${r['Allowed']:.2f}",f"${r['Patient Pays']:.2f}",f"${r['Insurance Pays']:.2f}"]
        for r in setup_breakdown]
    #data1.append(["Setup Total:", f"${df_setup['Price'].sum():.2f}"])
    data1.append(["", "Setup Total","","", f"${df_share['Patient Pays'].sum():.2f}",""])
    t1=Table(data1,colWidths=[50,175,35,60,60,60],hAlign="LEFT");t1.setStyle(tbl_style)
    
    
    
    el+=[t1,Spacer(1,6)]
   
    if has_rental:
        el.append(Paragraph("2) Monthly Rental Schedule", heading_style))
        data2=[["Month","Patient","Insurance"]]+[
            [r["Month"],f"${r['Patient Pays']:.2f}",f"${r['Insurance Pays']:.2f}"]
            for r in schedule]
        #t2=Table(data2,colWidths=[250, 160, 162],hAlign="LEFT");t2.setStyle(tbl_style)
        t2=Table(data2,colWidths=[160, 70, 70],hAlign="LEFT");t2.setStyle(tbl_style)
        el+=[t2,Spacer(1,6)]
    
    sec = 3 if has_rental else 2   # section numbers follow on when there is no rental
    data3=[["Category","Total"],
           ["Patient Paid",f"${total_patient:.2f}"],
           ["Insurance Paid",f"${total_insurance:.2f}"]]
    t3=Table(data3,colWidths=[180,100],hAlign="LEFT");t3.setStyle(tbl_style)
    el+=[Paragraph(f"{sec}) Estimated Totals",  heading_style), t3, Spacer(1,4)]
    data4=[["If patient pays everything upfront:",f"${total_patient:.2f}"]]
    t4=Table(data4,colWidths=[180,100],hAlign="LEFT");#t4.setStyle(tbl_style)
    el+=[Paragraph(f"{sec+1}) Optional Full Prepay Amount", heading_style), t4, Spacer(1,4)]
    data5=[["Description","Total"],["Combined Cost",f"${total_upfront:.2f}"]]
    t5=Table(data5,colWidths=[180,100],hAlign="LEFT");t5.setStyle(tbl_style)
    el+=[Paragraph(f"{sec+2}) Overall Cost Summary", heading_style), t5, Spacer(1,6)]
    if has_rental:
        el.append(Paragraph("Please select one:   [ ] Monthly Rental Option     [ ] Lump Sum Payment",
                            ParagraphStyle('footer',fontSize=8)))
        el.append(Spacer(1,6))
    el.append(Paragraph("Patient Signature: __________________________   Date: __________________",
                        ParagraphStyle('footer',fontSize=8)))
    doc.build(el)
    buf.seek(0)
    col2.markdown('<span style="color:green; font-weight:bold; font-size:16px;">✅ PDF Generated Successfully</span>', unsafe_allow_html=True)
    el.append(Spacer(1,10))
    col2.download_button("Download PDF", buf, "cpap_eob.pdf", "application/pdf")
