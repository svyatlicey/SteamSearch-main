import os
from threading import Lock
from datetime import datetime

import json
import requests

from flask import Flask, render_template, request, jsonify


app = Flask(__name__)
app.secret_key = 'steam_analyzer_secret_key'

CONFIG_FILE = "config.json"
GENRE_CACHE_FILE = "genre_cache.json"

cache_lock = Lock()

def load_config():
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, 'r') as f:
            return json.load(f)
    return {"api_key": ""}

def save_config(config):
    with open(CONFIG_FILE, 'w') as f:
        json.dump(config, f)

def load_genre_cache():
    if os.path.exists(GENRE_CACHE_FILE):
        with open(GENRE_CACHE_FILE, 'r') as f:
            return json.load(f)
    return {}

def save_genre_cache(cache):
    with open(GENRE_CACHE_FILE, 'w') as f:
        json.dump(cache, f)

class SteamAnalyzer:
    def __init__(self, api_key):
        self.api_key = api_key
        self.session = requests.Session()
        self.genre_cache = load_genre_cache()

    def resolve_vanity_url(self, vanity):
        url = "https://api.steampowered.com/ISteamUser/ResolveVanityURL/v0001/"
        params = {"key": self.api_key, "vanityurl": vanity}
        try:
            resp = self.session.get(url, params=params, timeout=10)
            data = resp.json()
            if data["response"]["success"] == 1:
                return data["response"]["steamid"]
        except Exception as e:
            print(f"Resolve error: {e}")
        return None

    def get_player_summaries(self, steamid):
        url = "https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v0002/"
        params = {"key": self.api_key, "steamids": steamid}
        try:
            resp = self.session.get(url, params=params, timeout=10)
            data = resp.json()
            players = data.get("response", {}).get("players", [])
            return players[0] if players else None
        except Exception as e:
            print(f"Error getting player summaries: {e}")
            return None

    def get_friend_list(self, steamid):
        url = "https://api.steampowered.com/ISteamUser/GetFriendList/v0001/"
        params = {"key": self.api_key, "steamid": steamid, "relationship": "friend"}
        try:
            resp = self.session.get(url, params=params, timeout=10)
            data = resp.json()
            return data.get("friendslist", {}).get("friends", [])
        except:
            return []

    def get_owned_games(self, steamid):
        url = "https://api.steampowered.com/IPlayerService/GetOwnedGames/v0001/"
        params = {
            "key": self.api_key,
            "steamid": steamid,
            "include_appinfo": True,
            "include_played_free_games": True
        }
        try:
            resp = self.session.get(url, params=params, timeout=10)
            data = resp.json()
            return data.get("response", {}).get("games", [])
        except:
            return []

    def get_recently_played_games(self, steamid):
        url = "https://api.steampowered.com/IPlayerService/GetRecentlyPlayedGames/v0001/"
        params = {"key": self.api_key, "steamid": steamid, "count": 10}
        try:
            resp = self.session.get(url, params=params, timeout=10)
            data = resp.json()
            return data.get("response", {}).get("games", [])
        except:
            return []

    def get_user_groups(self, steamid):
        url = "https://api.steampowered.com/ISteamUser/GetUserGroupList/v0001/"
        params = {"key": self.api_key, "steamid": steamid}
        try:
            resp = self.session.get(url, params=params, timeout=10)
            data = resp.json()
            return data.get("response", {}).get("groups", [])
        except:
            return []

    def get_game_details(self, appid):
        with cache_lock:
            if str(appid) in self.genre_cache:
                return self.genre_cache[str(appid)]

        url = "https://store.steampowered.com/api/appdetails"
        params = {"appids": appid, "l": "russian"}
        try:
            resp = self.session.get(url, params=params, timeout=5)
            data = resp.json()
            if data and str(appid) in data and data[str(appid)]["success"]:
                game_data = data[str(appid)]["data"]
                genres = [g["description"] for g in game_data.get("genres", [])]
                is_free = game_data.get("is_free", False)
                result = {
                    "name": game_data.get("name", ""),
                    "genres": genres,
                    "is_free": is_free,
                }
            else:
                result = {"name": "", "genres": [], "is_free": None}
        except Exception as e:
            print(f"Error fetching game {appid}: {e}")
            result = {"name": "", "genres": [], "is_free": None}

        with cache_lock:
            self.genre_cache[str(appid)] = result
            save_genre_cache(self.genre_cache)
        return result

    def analyze_profile(self, identifier):
        if identifier.isdigit():
            steamid = identifier
        else:
            steamid = self.resolve_vanity_url(identifier)
            if not steamid:
                return {"error": "Не удалось преобразовать Vanity URL в SteamID"}

        summary = self.get_player_summaries(steamid)
        if not summary:
            return {"error": "Профиль не найден или скрыт"}

        friends = self.get_friend_list(steamid)
        games_raw = self.get_owned_games(steamid)
        recent = self.get_recently_played_games(steamid)
        groups = self.get_user_groups(steamid)

        friend_ids = [f["steamid"] for f in friends]
        friend_summaries = []
        for i in range(0, len(friend_ids), 100):
            chunk = friend_ids[i:i+100]
            params = {"key": self.api_key, "steamids": ",".join(chunk)}
            url = "https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v0002/"
            resp = self.session.get(url, params=params, timeout=10)
            data = resp.json()
            friend_summaries.extend(data.get("response", {}).get("players", []))

        games_enhanced = []
        for game in games_raw:
            appid = game.get("appid")
            details = self.get_game_details(appid)
            game_info = {
                "appid": appid,
                "name": game.get("name", details.get("name", f"Game {appid}")),
                "playtime_hours": round(game.get("playtime_forever", 0) / 60, 1),
                "genres": details.get("genres", []),
                "is_free": details.get("is_free", False),
            }
            games_enhanced.append(game_info)

        # Получаем дату регистрации и страну из API
        timecreated = summary.get('timecreated')
        join_date = datetime.fromtimestamp(timecreated).strftime('%Y-%m-%d') if timecreated else None
        country = summary.get('loccountrycode')  # двухбуквенный код страны

        result = {
            "steamid": steamid,
            "summary": summary,
            "join_date": join_date or "недоступно",
            "country": country or "недоступно",
            "games": games_enhanced,
            "friends": [{
                "steamid": f["steamid"],
                "personaname": next((s.get("personaname", f["steamid"]) for s in friend_summaries if s["steamid"] == f["steamid"]), f["steamid"]),
                "avatar": next((s.get("avatar", "") for s in friend_summaries if s["steamid"] == f["steamid"]), "")
            } for f in friends],
            "recent": recent,
            "groups": groups
        }
        return result


@app.route('/')
def index():
    return render_template('index.html')

@app.route('/save_key', methods=['POST'])
def save_key():
    data = request.get_json()
    api_key = data.get('api_key', '').strip()
    config = load_config()
    config['api_key'] = api_key
    save_config(config)
    return jsonify({"status": "ok"})

@app.route('/get_key', methods=['GET'])
def get_key():
    config = load_config()
    return jsonify({"api_key": config.get('api_key', '')})

@app.route('/load_profile', methods=['POST'])
def load_profile():
    data = request.get_json()
    identifier = data.get('identifier', '').strip()
    api_key = data.get('api_key', '').strip()
    if not api_key:
        config = load_config()
        api_key = config.get('api_key', '')
    if not api_key:
        return jsonify({"error": "Не указан API ключ"}), 400
    if not identifier:
        return jsonify({"error": "Не указан идентификатор профиля"}), 400

    analyzer = SteamAnalyzer(api_key)
    try:
        profile_data = analyzer.analyze_profile(identifier)
        if "error" in profile_data:
            return jsonify({"error": profile_data["error"]}), 400
        return jsonify(profile_data)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)