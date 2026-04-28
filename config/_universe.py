"""NSE stock universe — DATA ONLY.

This file is rewritten in place by ``python -m config.stocks --refresh``.
Do not add functions or imports beyond the dict and its TypedDict — the
``--refresh`` writer regenerates the whole file and would clobber them.

Everything else (CLI, load_to_db, refresh_from_nse) lives in
``config/stocks.py``.
"""

from __future__ import annotations

from typing import TypedDict


class StockMeta(TypedDict):
    yf_symbol: str
    sector: str
    name: str


NIFTY_500: dict[str, StockMeta] = {
    # ---- Banking ----
    "HDFCBANK":   {"yf_symbol": "HDFCBANK.NS",   "sector": "Banking",        "name": "HDFC Bank"},
    "ICICIBANK":  {"yf_symbol": "ICICIBANK.NS",  "sector": "Banking",        "name": "ICICI Bank"},
    "SBIN":       {"yf_symbol": "SBIN.NS",       "sector": "Banking",        "name": "State Bank of India"},
    "KOTAKBANK":  {"yf_symbol": "KOTAKBANK.NS",  "sector": "Banking",        "name": "Kotak Mahindra Bank"},
    "AXISBANK":   {"yf_symbol": "AXISBANK.NS",   "sector": "Banking",        "name": "Axis Bank"},
    "INDUSINDBK": {"yf_symbol": "INDUSINDBK.NS", "sector": "Banking",        "name": "IndusInd Bank"},
    "BANKBARODA": {"yf_symbol": "BANKBARODA.NS", "sector": "Banking",        "name": "Bank of Baroda"},
    "PNB":        {"yf_symbol": "PNB.NS",        "sector": "Banking",        "name": "Punjab National Bank"},
    "CANBK":      {"yf_symbol": "CANBK.NS",      "sector": "Banking",        "name": "Canara Bank"},
    "IDFCFIRSTB": {"yf_symbol": "IDFCFIRSTB.NS", "sector": "Banking",        "name": "IDFC First Bank"},
    "AUBANK":     {"yf_symbol": "AUBANK.NS",     "sector": "Banking",        "name": "AU Small Finance Bank"},
    "FEDERALBNK": {"yf_symbol": "FEDERALBNK.NS", "sector": "Banking",        "name": "Federal Bank"},

    # ---- Financial Services ----
    "BAJFINANCE":  {"yf_symbol": "BAJFINANCE.NS",  "sector": "Financial Services", "name": "Bajaj Finance"},
    "BAJAJFINSV":  {"yf_symbol": "BAJAJFINSV.NS",  "sector": "Financial Services", "name": "Bajaj Finserv"},
    "HDFCLIFE":    {"yf_symbol": "HDFCLIFE.NS",    "sector": "Financial Services", "name": "HDFC Life Insurance"},
    "SBILIFE":     {"yf_symbol": "SBILIFE.NS",     "sector": "Financial Services", "name": "SBI Life Insurance"},
    "ICICIPRULI":  {"yf_symbol": "ICICIPRULI.NS",  "sector": "Financial Services", "name": "ICICI Prudential Life"},
    "ICICIGI":     {"yf_symbol": "ICICIGI.NS",     "sector": "Financial Services", "name": "ICICI Lombard General Insurance"},
    "LICI":        {"yf_symbol": "LICI.NS",        "sector": "Financial Services", "name": "Life Insurance Corporation"},
    "MUTHOOTFIN":  {"yf_symbol": "MUTHOOTFIN.NS",  "sector": "Financial Services", "name": "Muthoot Finance"},
    "CHOLAFIN":    {"yf_symbol": "CHOLAFIN.NS",    "sector": "Financial Services", "name": "Cholamandalam Investment"},
    "SBICARD":     {"yf_symbol": "SBICARD.NS",     "sector": "Financial Services", "name": "SBI Cards"},
    "PFC":         {"yf_symbol": "PFC.NS",         "sector": "Financial Services", "name": "Power Finance Corporation"},
    "RECLTD":      {"yf_symbol": "RECLTD.NS",      "sector": "Financial Services", "name": "REC Limited"},

    # ---- IT ----
    "TCS":         {"yf_symbol": "TCS.NS",         "sector": "IT", "name": "Tata Consultancy Services"},
    "INFY":        {"yf_symbol": "INFY.NS",        "sector": "IT", "name": "Infosys"},
    "WIPRO":       {"yf_symbol": "WIPRO.NS",       "sector": "IT", "name": "Wipro"},
    "HCLTECH":     {"yf_symbol": "HCLTECH.NS",     "sector": "IT", "name": "HCL Technologies"},
    "TECHM":       {"yf_symbol": "TECHM.NS",       "sector": "IT", "name": "Tech Mahindra"},
    "LTIM":        {"yf_symbol": "LTIM.NS",        "sector": "IT", "name": "LTIMindtree"},
    "MPHASIS":     {"yf_symbol": "MPHASIS.NS",     "sector": "IT", "name": "Mphasis"},
    "COFORGE":     {"yf_symbol": "COFORGE.NS",     "sector": "IT", "name": "Coforge"},
    "PERSISTENT":  {"yf_symbol": "PERSISTENT.NS",  "sector": "IT", "name": "Persistent Systems"},

    # ---- Energy ----
    "RELIANCE":   {"yf_symbol": "RELIANCE.NS",   "sector": "Energy", "name": "Reliance Industries"},
    "ONGC":       {"yf_symbol": "ONGC.NS",       "sector": "Energy", "name": "Oil & Natural Gas Corp"},
    "IOC":        {"yf_symbol": "IOC.NS",        "sector": "Energy", "name": "Indian Oil Corporation"},
    "BPCL":       {"yf_symbol": "BPCL.NS",       "sector": "Energy", "name": "Bharat Petroleum"},
    "GAIL":       {"yf_symbol": "GAIL.NS",       "sector": "Energy", "name": "GAIL India"},
    "COALINDIA":  {"yf_symbol": "COALINDIA.NS",  "sector": "Energy", "name": "Coal India"},
    "POWERGRID":  {"yf_symbol": "POWERGRID.NS",  "sector": "Power",  "name": "Power Grid Corporation"},
    "NTPC":       {"yf_symbol": "NTPC.NS",       "sector": "Power",  "name": "NTPC"},
    "TATAPOWER":  {"yf_symbol": "TATAPOWER.NS",  "sector": "Power",  "name": "Tata Power"},
    "ADANIPOWER": {"yf_symbol": "ADANIPOWER.NS", "sector": "Power",  "name": "Adani Power"},

    # ---- Auto ----
    "MARUTI":     {"yf_symbol": "MARUTI.NS",     "sector": "Auto", "name": "Maruti Suzuki"},
    "M&M":        {"yf_symbol": "M&M.NS",        "sector": "Auto", "name": "Mahindra & Mahindra"},
    "TATAMOTORS": {"yf_symbol": "TATAMOTORS.NS", "sector": "Auto", "name": "Tata Motors"},
    "BAJAJ-AUTO": {"yf_symbol": "BAJAJ-AUTO.NS", "sector": "Auto", "name": "Bajaj Auto"},
    "EICHERMOT":  {"yf_symbol": "EICHERMOT.NS",  "sector": "Auto", "name": "Eicher Motors"},
    "HEROMOTOCO": {"yf_symbol": "HEROMOTOCO.NS", "sector": "Auto", "name": "Hero MotoCorp"},
    "TVSMOTOR":   {"yf_symbol": "TVSMOTOR.NS",   "sector": "Auto", "name": "TVS Motor Company"},
    "ASHOKLEY":   {"yf_symbol": "ASHOKLEY.NS",   "sector": "Auto", "name": "Ashok Leyland"},
    "BOSCHLTD":   {"yf_symbol": "BOSCHLTD.NS",   "sector": "Auto", "name": "Bosch"},
    "MOTHERSON":  {"yf_symbol": "MOTHERSON.NS",  "sector": "Auto", "name": "Samvardhana Motherson"},

    # ---- Pharma ----
    "SUNPHARMA":  {"yf_symbol": "SUNPHARMA.NS",  "sector": "Pharma", "name": "Sun Pharmaceutical"},
    "DRREDDY":    {"yf_symbol": "DRREDDY.NS",    "sector": "Pharma", "name": "Dr Reddy's Laboratories"},
    "CIPLA":      {"yf_symbol": "CIPLA.NS",      "sector": "Pharma", "name": "Cipla"},
    "DIVISLAB":   {"yf_symbol": "DIVISLAB.NS",   "sector": "Pharma", "name": "Divi's Laboratories"},
    "LUPIN":      {"yf_symbol": "LUPIN.NS",      "sector": "Pharma", "name": "Lupin"},
    "BIOCON":     {"yf_symbol": "BIOCON.NS",     "sector": "Pharma", "name": "Biocon"},
    "AUROPHARMA": {"yf_symbol": "AUROPHARMA.NS", "sector": "Pharma", "name": "Aurobindo Pharma"},
    "TORNTPHARM": {"yf_symbol": "TORNTPHARM.NS", "sector": "Pharma", "name": "Torrent Pharmaceuticals"},
    "ZYDUSLIFE":  {"yf_symbol": "ZYDUSLIFE.NS",  "sector": "Pharma", "name": "Zydus Lifesciences"},
    "APOLLOHOSP": {"yf_symbol": "APOLLOHOSP.NS", "sector": "Healthcare", "name": "Apollo Hospitals"},
    "MAXHEALTH":  {"yf_symbol": "MAXHEALTH.NS",  "sector": "Healthcare", "name": "Max Healthcare"},
    "FORTIS":     {"yf_symbol": "FORTIS.NS",     "sector": "Healthcare", "name": "Fortis Healthcare"},

    # ---- FMCG ----
    "HINDUNILVR":  {"yf_symbol": "HINDUNILVR.NS",  "sector": "FMCG", "name": "Hindustan Unilever"},
    "ITC":         {"yf_symbol": "ITC.NS",         "sector": "FMCG", "name": "ITC"},
    "NESTLEIND":   {"yf_symbol": "NESTLEIND.NS",   "sector": "FMCG", "name": "Nestle India"},
    "BRITANNIA":   {"yf_symbol": "BRITANNIA.NS",   "sector": "FMCG", "name": "Britannia Industries"},
    "DABUR":       {"yf_symbol": "DABUR.NS",       "sector": "FMCG", "name": "Dabur India"},
    "MARICO":      {"yf_symbol": "MARICO.NS",      "sector": "FMCG", "name": "Marico"},
    "GODREJCP":    {"yf_symbol": "GODREJCP.NS",    "sector": "FMCG", "name": "Godrej Consumer Products"},
    "COLPAL":      {"yf_symbol": "COLPAL.NS",      "sector": "FMCG", "name": "Colgate-Palmolive India"},
    "TATACONSUM":  {"yf_symbol": "TATACONSUM.NS",  "sector": "FMCG", "name": "Tata Consumer Products"},
    "UBL":         {"yf_symbol": "UBL.NS",         "sector": "FMCG", "name": "United Breweries"},
    "VBL":         {"yf_symbol": "VBL.NS",         "sector": "FMCG", "name": "Varun Beverages"},

    # ---- Metals ----
    "TATASTEEL":   {"yf_symbol": "TATASTEEL.NS",   "sector": "Metals", "name": "Tata Steel"},
    "JSWSTEEL":    {"yf_symbol": "JSWSTEEL.NS",    "sector": "Metals", "name": "JSW Steel"},
    "HINDALCO":    {"yf_symbol": "HINDALCO.NS",    "sector": "Metals", "name": "Hindalco Industries"},
    "VEDL":        {"yf_symbol": "VEDL.NS",        "sector": "Metals", "name": "Vedanta"},
    "JINDALSTEL":  {"yf_symbol": "JINDALSTEL.NS",  "sector": "Metals", "name": "Jindal Steel & Power"},
    "NMDC":        {"yf_symbol": "NMDC.NS",        "sector": "Metals", "name": "NMDC"},
    "SAIL":        {"yf_symbol": "SAIL.NS",        "sector": "Metals", "name": "Steel Authority of India"},
    "HINDZINC":    {"yf_symbol": "HINDZINC.NS",    "sector": "Metals", "name": "Hindustan Zinc"},

    # ---- Cement ----
    "ULTRACEMCO":  {"yf_symbol": "ULTRACEMCO.NS",  "sector": "Cement", "name": "UltraTech Cement"},
    "GRASIM":      {"yf_symbol": "GRASIM.NS",      "sector": "Cement", "name": "Grasim Industries"},
    "SHREECEM":    {"yf_symbol": "SHREECEM.NS",    "sector": "Cement", "name": "Shree Cement"},
    "AMBUJACEM":   {"yf_symbol": "AMBUJACEM.NS",   "sector": "Cement", "name": "Ambuja Cements"},
    "ACC":         {"yf_symbol": "ACC.NS",         "sector": "Cement", "name": "ACC"},
    "DALBHARAT":   {"yf_symbol": "DALBHARAT.NS",   "sector": "Cement", "name": "Dalmia Bharat"},

    # ---- Telecom ----
    "BHARTIARTL":  {"yf_symbol": "BHARTIARTL.NS",  "sector": "Telecom", "name": "Bharti Airtel"},
    "IDEA":        {"yf_symbol": "IDEA.NS",        "sector": "Telecom", "name": "Vodafone Idea"},

    # ---- Consumer Durables / Paints ----
    "TITAN":       {"yf_symbol": "TITAN.NS",       "sector": "Consumer Durables", "name": "Titan Company"},
    "ASIANPAINT":  {"yf_symbol": "ASIANPAINT.NS",  "sector": "Consumer Durables", "name": "Asian Paints"},
    "BERGEPAINT":  {"yf_symbol": "BERGEPAINT.NS",  "sector": "Consumer Durables", "name": "Berger Paints"},
    "HAVELLS":     {"yf_symbol": "HAVELLS.NS",     "sector": "Consumer Durables", "name": "Havells India"},
    "VOLTAS":      {"yf_symbol": "VOLTAS.NS",      "sector": "Consumer Durables", "name": "Voltas"},
    "DIXON":       {"yf_symbol": "DIXON.NS",       "sector": "Consumer Durables", "name": "Dixon Technologies"},

    # ---- Capital Goods / Infra ----
    "LT":          {"yf_symbol": "LT.NS",          "sector": "Capital Goods", "name": "Larsen & Toubro"},
    "SIEMENS":     {"yf_symbol": "SIEMENS.NS",     "sector": "Capital Goods", "name": "Siemens"},
    "ABB":         {"yf_symbol": "ABB.NS",         "sector": "Capital Goods", "name": "ABB India"},
    "BHEL":        {"yf_symbol": "BHEL.NS",        "sector": "Capital Goods", "name": "Bharat Heavy Electricals"},
    "CUMMINSIND":  {"yf_symbol": "CUMMINSIND.NS",  "sector": "Capital Goods", "name": "Cummins India"},

    # ---- Adani group / Ports ----
    "ADANIPORTS":  {"yf_symbol": "ADANIPORTS.NS",  "sector": "Infra",   "name": "Adani Ports & SEZ"},
    "ADANIENT":    {"yf_symbol": "ADANIENT.NS",    "sector": "Diversified", "name": "Adani Enterprises"},
    "ADANIGREEN":  {"yf_symbol": "ADANIGREEN.NS",  "sector": "Power",   "name": "Adani Green Energy"},

    # ---- Chemicals ----
    "PIDILITIND":  {"yf_symbol": "PIDILITIND.NS",  "sector": "Chemicals", "name": "Pidilite Industries"},
    "UPL":         {"yf_symbol": "UPL.NS",         "sector": "Chemicals", "name": "UPL"},
    "SRF":         {"yf_symbol": "SRF.NS",         "sector": "Chemicals", "name": "SRF"},

    # ---- Real Estate ----
    "DLF":         {"yf_symbol": "DLF.NS",         "sector": "Real Estate", "name": "DLF"},
    "GODREJPROP":  {"yf_symbol": "GODREJPROP.NS", "sector": "Real Estate", "name": "Godrej Properties"},

    # ---- Retail / Internet ----
    "DMART":       {"yf_symbol": "DMART.NS",       "sector": "Retail",  "name": "Avenue Supermarts (DMart)"},
    "TRENT":       {"yf_symbol": "TRENT.NS",       "sector": "Retail",  "name": "Trent"},
    "ZOMATO":      {"yf_symbol": "ZOMATO.NS",      "sector": "Internet", "name": "Zomato"},
    "NYKAA":       {"yf_symbol": "NYKAA.NS",       "sector": "Internet", "name": "FSN E-Commerce (Nykaa)"},
    "PAYTM":       {"yf_symbol": "PAYTM.NS",       "sector": "Internet", "name": "One 97 Communications (Paytm)"},
    "POLICYBZR":   {"yf_symbol": "POLICYBZR.NS",   "sector": "Internet", "name": "PB Fintech (Policybazaar)"},
}
