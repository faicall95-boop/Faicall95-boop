import os
import urllib.request
import urllib.parse
import json
import time
import ssl
import threading
from flask import Flask

# ==========================================
# 🔑 CONFIGURATION TELEGRAM & CAPITAL
# ==========================================
TELEGRAM_TOKEN = "8800937654:AAHlICl2JWAPQf5glyB9W6kSXqywNyA4QuE" 
TELEGRAM_CHAT_ID = "617879156"

CAPITAL_TOTAL = 10000.0
RISQUE_POURCENT = 1.0

app = Flask(__name__)

@app.route('/')
def home():
    return "Bot en cours d'exécution !"

# ==========================================
# PARTIE 1 : LES 4 AGENTS D'ANALYSE (M30)
# ==========================================
def agent_trend(prices):
    if len(prices) < 20: return 0
    ma_fast = sum(prices[-5:]) / 5
    ma_slow = sum(prices[-20:]) / 20
    return 1 if ma_fast > ma_slow else -1

def agent_rsi(prices):
    if len(prices) < 15: return 0
    gains = losses = 0
    for i in range(-14, 0):
        diff = prices[i] - prices[i-1]
        if diff > 0: gains += diff
        else: losses -= diff
    rs = gains / (losses if losses != 0 else 1e-9)
    rsi = 100 - 100 / (1 + rs)
    if rsi < 30: return 1
    if rsi > 70: return -1
    return 0

def agent_supertrend(prices):
    if len(prices) < 20: return 0
    atr = sum([abs(prices[i] - prices[i-1]) for i in range(-10, 0)]) / 10
    multiplier = 3
    lower_band = min(prices[-10:]) 
    upper_band = max(prices[-10:])
    
    if prices[-1] > (lower_band + (atr * multiplier)):
        return 1 
    if prices[-1] < (upper_band - (atr * multiplier)):
        return -1 
    return 0

# --- L'AGENT VWAP TRANSFORMÉ EN POINT D'ENTRÉE ---
def agent_vwap_entree(closes, volumes):
    if len(closes) < 20: return 0
    
    # Calcul du VWAP des 20 dernières bougies
    if volumes and len(volumes) >= 20 and sum(volumes[-20:]) > 0:
        vwap = sum(c * v for c, v in zip(closes[-20:], volumes[-20:])) / sum(volumes[-20:])
    else:
        vwap = sum(closes[-20:]) / 20
        
    prix_actuel = closes[-1]
    prix_precedent = closes[-2]
    
    # LOGIQUE D'ENTRÉE :
    # Achat : Le prix était en dessous (ou proche) du VWAP et vient de le franchir à la hausse
    # Vente : Le prix était au-dessus (ou proche) du VWAP et vient de le franchir à la baisse
    if prix_precedent <= vwap * 1.001 and prix_actuel > vwap:
        return 1 # Signal d'achat sur cassure du VWAP
    if prix_precedent >= vwap * 0.999 and prix_actuel < vwap:
        return -1 # Signal de vente sur cassure du VWAP
        
    # Si le prix est déjà loin du VWAP, on ne vote pas (on attend un retour sur le VWAP)
    return 0

# ==========================================
# PARTIE 2 : L'AGENT DECISIONNEL (Règle du 3/4)
# ==========================================
def agent_conseil(prices, buys, sells):
    if len(prices) < 20: return "⏳ Données insuffisantes"
    if buys >= 3: return "🟢 **ACHAT FORT**"
    if sells >= 3: return "🔴 **VENTE FORTE**"
    return "⚪ ATTENDRE"

# ==========================================
# PARTIE 3 : RÉCUPÉRATION DES DONNÉES (M30)
# ==========================================
def recuperer_donnees_yahoo(symbole, interval="30m", range_period="1mo"):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbole}?interval={interval}&range={range_period}"
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}
    try:
        context = ssl._create_unverified_context()
        req = urllib.request.Request(url, headers=headers)
        requete = urllib.request.urlopen(req, timeout=10, context=context)
        donnees = json.loads(requete.read().decode('utf-8'))
        resultat = donnees['chart']['result'][0]
        prix_cloture = resultat['indicators']['quote'][0]['close']
        prix_haut = resultat['indicators']['quote'][0]['high']
        prix_bas = resultat['indicators']['quote'][0]['low']
        volumes = resultat['indicators']['quote'][0]['volume']
        
        closes = [p for p in prix_cloture if p is not None]
        highs = [p for p in prix_haut if p is not None]
        lows = [p for p in prix_bas if p is not None]
        vols = [v for v in volumes if v is not None]
        
        return closes, highs, lows, vols
    except Exception:
        return [], [], [], []

def calculer_atr(highs, lows, closes, periode=14):
    if len(closes) < periode + 1: return 0
    tr_list = []
    for i in range(-periode, 0):
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i-1]), abs(lows[i] - closes[i-1]))
        tr_list.append(tr)
    return sum(tr_list) / periode

# ==========================================
# PARTIE 4 : CALCULATEUR DE POSITION (TP 1:2 et 1:4)
# ==========================================
def calculer_taille_position(nom_actif, prix_entree, atr, type_conseil):
    risque_max_usd = CAPITAL_TOTAL * (RISQUE_POURCENT / 100)
    distance_sl = atr * 2 
    
    if distance_sl <= 0: return "Erreur ATR", 0, 0, 0

    if "VENTE" in type_conseil:
        prix_sl = prix_entree + distance_sl 
        prix_tp1 = prix_entree - (distance_sl * 2.0) 
        prix_tp2 = prix_entree - (distance_sl * 4.0) 
    else:
        prix_sl = prix_entree - distance_sl 
        prix_tp1 = prix_entree + (distance_sl * 2.0) 
        prix_tp2 = prix_entree + (distance_sl * 4.0) 
    
    # Calcul de la taille (Sécurisé)
    taille = "N/A"
    if "USD" in nom_actif:
        pip_size = 0.01 if "JPY" in nom_actif else 0.0001
        distance_pips = distance_sl / pip_size
        taille_calc = risque_max_usd / (distance_pips * 10.0)
        taille_calc = min(taille_calc, 5.0) # Sécurité max 5 lots
        taille = f"{taille_calc:.2f} lots"
    elif nom_actif == "GOLD":
        taille_calc = risque_max_usd / (distance_sl * 100)
        taille = f"{taille_calc:.2f} lots"
    elif nom_actif == "SILVER":
        taille_calc = risque_max_usd / (distance_sl * 5000)
        taille = f"{taille_calc:.2f} lots"
    elif "OIL" in nom_actif or "BRENT" in nom_actif:
        taille_calc = risque_max_usd / (distance_sl * 1000)
        taille = f"{taille_calc:.2f} contrats"
    elif nom_actif in ["BTC", "ETH", "SOL"]:
        taille_calc = risque_max_usd / distance_sl
        taille = f"{taille_calc:.4f} unités"
    elif nom_actif in ["NASDAQ", "FR40", "DE40", "DJ", "UK100", "SP500"]:
        taille_calc = risque_max_usd / distance_sl
        taille = f"{taille_calc:.2f} contrats"
        
    return taille, prix_sl, prix_tp1, prix_tp2

# ==========================================
# PARTIE 5 : ENVOI TELEGRAM & LOGIQUE
# ==========================================
def envoyer_alerte_telegram(message):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    data = {"chat_id": TELEGRAM_CHAT_ID, "text": message, "parse_mode": "Markdown"}
    data_encode = urllib.parse.urlencode(data).encode('utf-8')
    try:
        context = ssl._create_unverified_context()
        req = urllib.request.Request(url, data=data_encode)
        urllib.request.urlopen(req, timeout=10, context=context)
        print("✅ Message Telegram envoyé")
    except Exception as e:
        print(f"❌ Erreur Telegram : {e}")

def analyser_marche(nom, closes, highs, lows, vols):
    if not closes or len(closes) < 20: return None
    votes = [
        agent_trend(closes), 
        agent_rsi(closes), 
        agent_supertrend(closes), 
        agent_vwap_entree(closes, vols) # L'agent VWAP d'entrée
    ]
    buys = votes.count(1)
    sells = votes.count(-1)
    conseil_final = agent_conseil(closes, buys, sells)
    atr = calculer_atr(highs, lows, closes)
    
    return {"nom": nom, "prix": closes[-1], "buys": buys, "sells": sells, "conseil": conseil_final, "atr": atr}

# ==========================================
# PARTIE 6 : LA BOUCLE DU BOT
# ==========================================
def boucle_bot():
    print("🌍 Bot ULTIME (M30 - VWAP en Entrée) démarré.")
    envoyer_alerte_telegram(f"🌍 *Bot ULTIME V4 activé !* VWAP utilisé comme point d'entrée. TP1 (1:2), TP2 (1:4). Capital : {CAPITAL_TOTAL}$.")

    derniers_signaux_forts = {}
    
    actifs = {
        "BTC": "BTC-USD", "ETH": "ETH-USD", "SOL": "SOL-USD",
        "GOLD": "GC=F", "SILVER": "SI=F",
        "OIL (WTI)": "CL=F", "BRENT": "BZ=F",
        "NASDAQ": "NQ=F", "DJ": "^DJI", "SP500": "^GSPC",
        "FR40": "^FCHI", "DE40": "^GDAXI", "UK100": "^FTSE",
        "EURUSD": "EURUSD=X", "GBPUSD": "GBPUSD=X", "USDJPY": "USDJPY=X", "USDCHF": "USDCHF=X",
        "AUDUSD": "AUDUSD=X", "USDCAD": "USDCAD=X", "NZDUSD": "NZDUSD=X"
    }
    
    while True:
        print(f"\n--- Analyse M30 {time.strftime('%H:%M:%S')} ---")
        
        for nom, symbole in actifs.items():
            closes_m30, highs_m30, lows_m30, vols_m30 = recuperer_donnees_yahoo(symbole, "30m", "1mo")
            r = analyser_marche(nom, closes_m30, highs_m30, lows_m30, vols_m30)
            
            if r and ("ACHAT FORT" in r["conseil"] or "VENTE FORTE" in r["conseil"]):
                if derniers_signaux_forts.get(nom) != "DEJA_ENVOYE":
                    
                    emoji = "₿" if nom=="BTC" else "🪙" if nom in ["ETH","SOL"] else "🥇" if nom=="GOLD" else "🥈" if nom=="SILVER" else "🛢️" if "OIL" in nom or "BRENT" in nom else "💱" if "USD" in nom else "📈"
                    
                    if "ACHAT" in r["conseil"]:
                        titre = "🚀🚀 *SIGNAL D'ACHAT (M30)* 🚀🚀"
                    else:
                        titre = "🩸🩸 *SIGNAL DE VENTE (M30)* 🩸🩸"

                    taille_pos, prix_sl, prix_tp1, prix_tp2 = calculer_taille_position(nom, r['prix'], r['atr'], r["conseil"])

                    msg_alerte = (
                        f"{titre}\n\n"
                        f"{emoji} Actif : *{nom}*\n"
                        f"💰 Prix d'entrée (sur VWAP) : `{r['prix']:.4f} $`\n"
                        f"📊 Consensus : Achats {r['buys']}/4 | Ventes {r['sells']}/4\n\n"
                        f"🛑 *Stop-Loss* :\n"
                        f"👉 `{prix_sl:.4f} $`\n\n"
                        f"🎯 *Take Profit 1 (Fermer 50%)* :\n"
                        f"👉 `{prix_tp1:.4f} $`\n\n"
                        f"🏆 *Take Profit 2 (Fermer 50%)* :\n"
                        f"👉 `{prix_tp2:.4f} $`\n\n"
                        f"📦 *Taille de position (Risque 1%)* :\n"
                        f"👉 `{taille_pos}`\n\n"
                        f"⚠️ *Action* : Entrée validée par le VWAP. Ferme 50% au TP1, le reste au TP2."
                    )
                    
                    envoyer_alerte_telegram(msg_alerte)
                    derniers_signaux_forts[nom] = "DEJA_ENVOYE"
            else:
                derniers_signaux_forts[nom] = ""

        print("✅ Analyse terminée. Attente de 30 minutes...")
        time.sleep(1800)

# ==========================================
# LANCEMENT
# ==========================================
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    threading.Thread(target=boucle_bot, daemon=True).start()
    app.run(host="0.0.0.0", port=port)
