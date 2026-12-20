import requests
import json
import csv
import os
from datetime import datetime

CLIENT_ID = ""
CLIENT_SECRET = ""
ACCESS_TOKEN = ""

TRAKT_API_BASE_URL = "https://api.trakt.tv"
TRAKT_OAUTH_AUTHORIZE_URL = f"{TRAKT_API_BASE_URL}/oauth/authorize"
TRAKT_OAUTH_TOKEN_URL = f"{TRAKT_API_BASE_URL}/oauth/token"
REDIRECT_URI = "urn:ietf:wg:oauth:2.0:oob"

LETTERBOXD_WATCHED_HEADERS = ['Title', 'Year', 'WatchedDate', 'Rating', 'imdbID', 'tmdbID', 'Review']
LETTERBOXD_LIST_HEADERS = ['Title', 'Year', 'imdbID', 'tmdbID']
LETTERBOXD_RATINGS_HEADERS = ['Title', 'Year', 'Rating', 'imdbID', 'tmdbID']

def load_config():
    """Load saved credentials or prompt for missing values."""
    global CLIENT_ID, CLIENT_SECRET, ACCESS_TOKEN
    config_file = "trakt_config.json"
    try:
        with open(config_file, 'r') as f:
            config = json.load(f)
            CLIENT_ID = config.get("CLIENT_ID")
            CLIENT_SECRET = config.get("CLIENT_SECRET")
            ACCESS_TOKEN = config.get("ACCESS_TOKEN")
            if not CLIENT_ID or not CLIENT_SECRET:
                print("The configuration file is missing the client ID or secret.")
                setup_credentials(config_file)
    except FileNotFoundError:
        print("Configuration file not found. Enter your credentials.")
        setup_credentials(config_file)

def setup_credentials(config_file):
    """Prompt for and save the client ID and secret."""
    global CLIENT_ID, CLIENT_SECRET
    CLIENT_ID = input("Enter your Trakt.tv client ID: ").strip()
    CLIENT_SECRET = input("Enter your Trakt.tv client secret: ").strip()
    with open(config_file, 'w') as f:
        json.dump({"CLIENT_ID": CLIENT_ID, "CLIENT_SECRET": CLIENT_SECRET, "ACCESS_TOKEN": ""}, f)
    print(f"Saved credentials to '{config_file}'.")

def save_access_token(token_data):
    """Save the access token, refresh token and expiration details."""
    global ACCESS_TOKEN
    config_file = "trakt_config.json"
    ACCESS_TOKEN = token_data.get("access_token")
    config_data = {}
    if os.path.exists(config_file):
        with open(config_file, 'r') as f:
            config_data = json.load(f)

    config_data["ACCESS_TOKEN"] = ACCESS_TOKEN
    config_data["REFRESH_TOKEN"] = token_data.get("refresh_token")
    config_data["TOKEN_EXPIRES_IN"] = token_data.get("expires_in")
    config_data["TOKEN_CREATED_AT"] = token_data.get("created_at")

    with open(config_file, 'w') as f:
        json.dump(config_data, f)
    print("Access token saved.")

def get_trakt_pin_authorization():
    """Guide the user through PIN authorization and exchange the PIN for tokens."""
    global ACCESS_TOKEN

    if ACCESS_TOKEN:
        print("Found a saved token. This prototype still requires a new PIN.")

    print("-" * 50)
    print("Trakt.tv PIN authorization")
    print("1. Open https://trakt.tv/oauth/applications in your browser.")
    print(f"2. Find your app by name or client ID ({CLIENT_ID}) and click AUTHORIZE.")
    print("3. Copy the eight-digit PIN from the page that opens.")
    print("-" * 50)

    pin_code = input("Enter your eight-digit Trakt.tv PIN: ").strip()

    token_payload = {
        "code": pin_code,
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "redirect_uri": REDIRECT_URI,
        "grant_type": "authorization_code"
    }

    try:
        response = requests.post(TRAKT_OAUTH_TOKEN_URL, json=token_payload)
        response.raise_for_status()
        token_data = response.json()

        save_access_token(token_data)
        print("Trakt.tv authorization succeeded.")
        return True
    except requests.exceptions.RequestException as e:
        print(f"Could not obtain a Trakt.tv access token: {e}")
        if response is not None:
            print(f"Response body: {response.text}")
        return False

def trakt_api_request(endpoint, params=None):
    """Send an authenticated request to the Trakt API."""
    if not ACCESS_TOKEN:
        print("No access token found. Authorize the app first.")
        return None

    headers = {
        "Content-Type": "application/json",
        "trakt-api-version": "2",
        "trakt-api-key": CLIENT_ID,
        "Authorization": f"Bearer {ACCESS_TOKEN}"
    }

    try:
        response = requests.get(f"{TRAKT_API_BASE_URL}{endpoint}", headers=headers, params=params)
        response.raise_for_status()
        return response.json()
    except requests.exceptions.RequestException as e:
        print(f"Trakt API request failed ({endpoint}): {e}")
        if response is not None:
            print(f"Response body: {response.text}")
        return None

def get_watched_movies():
    """Fetch the first page of movie history and keep the last entry per IMDb ID in response order."""
    print("Fetching movie history...")
    # Pagination is still pending. Only the first page is exported.
    data = trakt_api_request("/sync/history/movies", params={"extended": "full"})

    processed_movies = {}
    if data:
        for item in data:
            movie_info = item.get("movie", {})
            if not movie_info: continue

            imdb_id = movie_info.get("ids", {}).get("imdb")
            if not imdb_id: continue

            watched_at_str = item.get("watched_at")
            watched_date = ""
            if watched_at_str:
                try:
                    watched_date = datetime.fromisoformat(watched_at_str.replace("Z", "+00:00")).strftime('%Y-%m-%d')
                except ValueError:
                    pass

            processed_movies[imdb_id] = {
                'Title': movie_info.get("title"),
                'Year': movie_info.get("year"),
                'WatchedDate': watched_date,
                'imdbID': imdb_id,
                'tmdbID': movie_info.get("ids", {}).get("tmdb"),
                'Rating': None
            }
        print(f"Watched movies found: {len(processed_movies)}")
        return list(processed_movies.values())
    return []

def get_movie_ratings(watched_movies_list):
    """Match ratings to watched movies by IMDb ID and halve each Trakt score."""
    print("Fetching movie ratings...")
    data = trakt_api_request("/sync/ratings/movies", params={"extended": "full"})

    if not data:
        print("No ratings found or the request failed.")
        return watched_movies_list

    ratings_map = {}
    for item in data:
        movie_info = item.get("movie", {})
        imdb_id = movie_info.get("ids", {}).get("imdb")
        if imdb_id and "rating" in item:
            letterboxd_rating = item["rating"] / 2.0
            ratings_map[imdb_id] = letterboxd_rating

    for movie in watched_movies_list:
        if movie['imdbID'] in ratings_map:
            movie['Rating'] = ratings_map[movie['imdbID']]

    print(f"Movies with ratings processed: {len(ratings_map)}")
    return watched_movies_list

def get_watchlist_movies():
    """Fetch movies from the watchlist."""
    print("Fetching the watchlist...")
    data = trakt_api_request("/sync/watchlist/movies", params={"extended": "full"})

    watchlist_movies = []
    if data:
        for item in data:
            movie_info = item.get("movie", {})
            if movie_info and movie_info.get("ids", {}).get("imdb"):
                watchlist_movies.append({
                    'Title': movie_info.get("title"),
                    'Year': movie_info.get("year"),
                    'imdbID': movie_info.get("ids", {}).get("imdb"),
                    'tmdbID': movie_info.get("ids", {}).get("tmdb")
                })
        print(f"Watchlist movies found: {len(watchlist_movies)}")
    return watchlist_movies

def get_custom_lists():
    """Fetch custom lists and their movies, keyed by list slug."""
    print("Fetching custom lists...")
    lists_data = trakt_api_request("/users/me/lists")

    all_custom_lists_items = {}

    if not lists_data:
        print("No custom lists found.")
        return all_custom_lists_items

    for lst in lists_data:
        list_name = lst.get("name")
        list_slug = lst.get("ids", {}).get("slug")
        if not list_name or not list_slug:
            continue

        print(f"Fetching movies from '{list_name}'...")
        list_items_data = trakt_api_request(f"/users/me/lists/{list_slug}/items/movies", params={"extended": "full"})

        current_list_movies = []
        if list_items_data:
            for item in list_items_data:
                movie_info = item.get("movie", {})
                if movie_info and movie_info.get("ids", {}).get("imdb"):
                    current_list_movies.append({
                        'Title': movie_info.get("title"),
                        'Year': movie_info.get("year"),
                        'imdbID': movie_info.get("ids", {}).get("imdb"),
                        'tmdbID': movie_info.get("ids", {}).get("tmdb")
                    })
            all_custom_lists_items[list_slug] = current_list_movies
            print(f"Movies added to '{list_name}': {len(current_list_movies)}")

    return all_custom_lists_items

def write_to_csv(filename, data, headers):
    """Write the specified columns to a UTF-8 CSV file for nonempty results."""
    if not data:
        print(f"No data for {filename}. Skipping file creation.")
        return

    try:
        with open(filename, 'w', newline='', encoding='utf-8') as csvfile:
            writer = csv.DictWriter(csvfile, fieldnames=headers)
            writer.writeheader()
            for row in data:
                filtered_row = {key: row.get(key) for key in headers}
                writer.writerow(filtered_row)
        print(f"Wrote data to '{filename}'.")
    except IOError:
        print(f"Could not write to '{filename}'.")

def main():
    print("Starting the Trakt.tv to Letterboxd export...")

    load_config()

    if not CLIENT_ID or not CLIENT_SECRET:
        print("Missing client ID or secret. Exiting.")
        return

    if not get_trakt_pin_authorization():
        print("Authorization failed. Exiting.")
        return

    # Merge ratings into the diary and leave reviews blank.
    watched_movies = get_watched_movies()
    if watched_movies:
        watched_movies_with_ratings = get_movie_ratings(watched_movies)
        for movie in watched_movies_with_ratings:
            movie['Review'] = ''
        write_to_csv("letterboxd_watched_films_diary.csv", watched_movies_with_ratings, LETTERBOXD_WATCHED_HEADERS)

    watchlist = get_watchlist_movies()
    write_to_csv("letterboxd_watchlist.csv", watchlist, LETTERBOXD_LIST_HEADERS)

    custom_lists_data = get_custom_lists()
    for list_slug, movies_in_list in custom_lists_data.items():
        safe_list_name = "".join(c if c.isalnum() else "_" for c in list_slug)
        write_to_csv(f"letterboxd_list_{safe_list_name}.csv", movies_in_list, LETTERBOXD_LIST_HEADERS)

    print("-" * 50)
    print("Export finished.")
    print("You can now upload the generated CSV files to Letterboxd.")
    print("Check the files before uploading. Imports may be difficult to undo.")

if __name__ == "__main__":
    main()
