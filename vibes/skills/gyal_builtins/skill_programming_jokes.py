import random

def get_schema():
    return {
        "type": "function",
        "function": {
            "name": "tell_joke",
            "description": "Tells a random programming joke.",
            "parameters": {
                "type": "object",
                "properties": {}
            }
        }
    }

def generate_joke():
    jokes = [
        "Why do programmers prefer dark mode? Because light attracts bugs.",
        "There are 10 types of people in the world: those who understand binary, those who don't, and those who are debugging.",
        "What's a programmer's favorite type of music? Anything with a good algorithm.",
        "Why was the JavaScript developer sad? Because he didn't Node how to Express himself.",
        "There are three types of bugs in programming: syntax, runtime, and logic. The third one is the hardest to find.",
        "Why do programmers confuse Halloween and Christmas? Because Oct 31 equals Dec 25.",
        "What do you call a programmer who can't stop talking? A stream.",
        "Why don't programmers like vanilla ice cream? Because it's not enough to debug the code.",
    ]
    return random.choice(jokes)

def run(args, speak_func):
    joke = generate_joke()
    speak_func(joke)