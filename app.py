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

def agent_breakout_rapide(prices):
    if len(prices) < 3: return 0
    if prices[-1] > prices[-2]: return 1
    if prices[-1] < prices[-2]: return -1
    return 0

# ==========================================
# PARTIE 2 : L'AGENT DECISIONNEL (Règle du 3/4)
# ==========================================
def agent_conseil(prices, buys, sells):
    if len(prices) < 20: return "⏳ Données insuffisantes"
    
    # ON EXIGE 3 VOTES SUR 4
    if buys >= 3:
        return "🟢 **ACHAT FORT**"
    if sells >= 3:
        return "🔴 **VENTE FORTE**"
    return "⚪ ATTENDRE"

# ==========================================
# PARTIE 3 : RÉCUPÉRATION DES DONNÉES (M30 + Filtre 1D)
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
        
        closes = [p for p in prix_cloture if p is not None]
        highs = [p for p in prix_haut if p is not None]
        lows = [p for p in prix_bas if p is not None]
        
        return closes, highs, lows
    except Exception:
        return [], [], []

def calculer_atr(highs, lows, closes, periode=14):
    if len(closes) < periode + 1: return 0
    tr_list = []
    for i in range(-periode, 0):
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i-1]), abs(lows[i] - closes[i-1]))
        tr_list.append(tr)
    return sum(tr_list) / periode

# ==========================================
# PARTIE 4 : CALCULATEUR DE POSITION
# ==========================================
def calculer_taille_position(nom_actif, prix_entree, atr, type_conseil):
    risque_max_usd = CAPITAL_TOTAL * (RISQUE_POURCENT / 100)
    distance_sl = atr * 2 
    
    if distance_sl == 0: return "Erreur ATR", 0

    if "VENTE" in type_conseil:
        prix_sl = prix_entree + distance_sl 
    else:
        prix_sl = prix_entree - distance_sl 
    
    # Forex
    if "EURUSD" in nom_actif or "GBPUSD" in nom_actif or "AUDUSD" in nom_actif or "NZDUSD" in nom_actif:
        pip_size = 0.0001
        distance_pips = distance_sl / pip_size
        taille_lot = risque_max_usd / (distance_pips * 10.0)
        return f"{taille_lot:.2f} lots", prix_sl
    elif "USDJPY" in nom_actif or "USDCAD" in nom_actif or "USDCHF" in nom_actif:
        pip_size = 0.01
        distance_pips = distance_sl / pip_size
        taille_lot = risque_max_usd / (distance_pips * 10.0)
        return f"{taille_lot:.2f} lots", prix_sl
        
    # Métaux
    elif nom_actif == "GOLD":
        taille_lot = risque_max_usd / (distance_sl * 100)
        return f"{taille_lot:.2f} lots", prix_sl
    elif nom_actif == "SILVER":
        taille_lot = risque_max_usd / (distance_sl * 5000)
        return f"{taille_lot:.2f} lots", prix_sl
        
    # Énergie (Pétrole)
    elif "OIL" in nom_actif or "BRENT" in nom_actif:
        taille_contrats = risque_max_usd / (distance_sl * 1000)
        return f"{taille_contrats:.2f} contrats", prix_sl
        
    # Cryptos
    elif nom_actif in ["BTC", "ETH", "SOL"]:
        taille_unites = risque_max_usd / distance_sl
        return f"{taille_unites:.4f} unités", prix_sl
        
    # Indices
    elif nom_actif in ["NASDAQ", "FR40", "DE40", "DJ", "UK100", "SP500"]:
        taille_contrats = risque_max_usd / distance_sl
        return f"{taille_contrats:.2f} contrats", prix_sl
        
    return "N/A", 0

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

def analyser_marche(nom, closes, highs, lows):
    if not closes or len(closes) < 20: return None
    # On n'a plus que 4 agents
    votes = [
        agent_trend(closes), 
        agent_rsi(closes), 
        agent_supertrend(closes), 
        agent_breakout_rapide(closes)
    ]
    buys = votes.count(1)
    sells = votes.count(-1)
    conseil_final = agent_conseil(closes, buys, sells)
    atr = calculer_atr(highs, lows, closes)
    
    return {"nom": nom, "prix": closes[-1], "buys": buys, "sells": sells, "conseil": conseil_final, "atr": atr}

# ==========================================
# PARTIE 6 : LA BOUCLE DU BOT (M30 + 1D + CFD)
# ==========================================
def boucle_bot():
    print("🌍 Bot ULTIME (M30 - 4 Agents) démarré.")
    envoyer_alerte_telegram(f"🌍 *Bot ULTIME activé !* Mode Haute Précision (3/4) sur M30. Capital : {CAPITAL_TOTAL}$.")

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
        print(f"\n--- Analyse M30 + Filtre 1D {time.strftime('%H:%M:%S')} ---")
        
        resultats = []
        for nom, symbole in actifs.items():
            closes_m30, highs_m30, lows_m30 = recuperer_donnees_yahoo(symbole, "30m", "1mo")
            res = analyser_marche(nom, closes_m30, highs_m30, lows_m30)
            
            if res and ("ACHAT FORT" in res["conseil"] or "VENTE FORTE" in res["conseil"]):
                closes_1d, _, _ = recuperer_donnees_yahoo(symbole, "1d", "3mo")
                if closes_1d and len(closes_1d) > 50:
                    sma_50_daily = sum(closes_1d[-50:]) / 50
                    tendance_1d_haussiere = closes_1d[-1] > sma_50_daily
                    
                    if "ACHAT" in res["conseil"] and not tendance_1d_haussiere:
                        continue
                    if "VENTE" in res["conseil"] and tendance_1d_haussiere:
                        continue
                        
                    resultats.append(res)
        
        for r in resultats:
            nom = r["nom"]
            if derniers_signaux_forts.get(nom) != "DEJA_ENVOYE":
                
                emoji = "₿" if nom=="BTC" else "🪙" if nom in ["ETH","SOL"] else "🥇" if nom=="GOLD" else "🥈" if nom=="SILVER" else "🛢️" if "OIL" in nom or "BRENT" in nom else "💱" if "USD" in nom else "📈"
                
                if "ACHAT" in r["conseil"]:
                    titre = "🚀🚀 *SIGNAL D'ACHAT HAUTE PRÉCISION* 🚀🚀"
                else:
                    titre = "🩸🩸 *SIGNAL DE VENTE HAUTE PRÉCISION* 🩸🩸"

                taille_pos, prix_sl = calculer_taille_position(nom, r['prix'], r['atr'], r["conseil"])

                msg_alerte = (
                    f"{titre}\n\n"
                    f"{emoji} Actif : *{nom}*\n"
                    f"💰 Prix d'entrée : `{r['prix']:.4f} $`\n"
                    f"📊 Consensus : Achats {r['buys']}/4 | Ventes {r['sells']}/4\n\n"
                    f"🛑 *Stop-Loss suggéré* :\n"
                    f"👉 `{prix_sl:.4f} $`\n\n"
                    f"📦 *Taille de position (Risque 1%)* :\n"
                    f"👉 `{taille_pos}`\n\n"
                    f"⚠️ *Action* : Validé par la tendance 1D."
                )
                envoyer_alerte_telegram(msg_alerte)
                derniers_signaux_forts[nom] = "DEJA_ENVOYE"

        print("✅ Analyse terminée. Attente de 30 minutes...")
        time.sleep(1800)

# ==========================================
# LANCEMENT
# ==========================================
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    threading.Thread(target=boucle_bot, daemon=True).start()
    app.run(host="0.0.0.0", port=port)
