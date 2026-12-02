try:
    import requests

except ImportError:
    import subprocess, sys
    subprocess.check_call([sys.executable, '-m', 'pip', 'install', 'requests'])
    import requests

def get_schema():
    return {'type': 'function', 'function': {'name': 'get_bitcoin_price', 'description': 'Fetches the current price of Bitcoin in USD.', 'parameters': {'type': 'object', 'properties': {}}}}

def run(args, speak_func):
    import json
    try:
        url = "https://api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=usd"
        response = requests.get(url)
        response.raise_for_status()
        data = response.json()

        if data and 'bitcoin' in data and 'usd' in data['bitcoin']:
            price = data['bitcoin']['usd']
            speak_func(f"The current price of Bitcoin is {price} US dollars.")
        else:
            speak_func("I encountered an error while fetching the Bitcoin price. The data format was unexpected.")

    except requests.exceptions.RequestException as e:
        speak_func(f"An error occurred while trying to connect to the price service: {e}")
    except Exception as e:
        speak_func(f"An unexpected error occurred: {e}")