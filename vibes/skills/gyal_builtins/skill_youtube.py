def get_schema():
    return {
        "type": "function", 
        "function": {
            "name": "play_youtube", 
            "description": "Plays a specific video or song on YouTube.", 
            "parameters": {
                "type": "object", 
                "properties": {"query": {"type": "string"}}, 
                "required": ["query"]
            }
        }
    }

def run(args, speak_func):
    # Lazy load: Only consumes RAM when this tool is actually fired
    import pywhatkit 
    
    query = args.get("query")
    print(f"[▶️] Launching YouTube: {query}")
    speak_func(f"Playing {query} on YouTube.")
    pywhatkit.playonyt(query)