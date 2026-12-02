import secrets
import string

def get_schema():
    return {
        'type': 'function',
        'function': {
            'name': 'password_generator',
            'description': 'Generates a secure, random password of the specified length.',
            'parameters': {
                'type': 'object',
                'properties': {
                    'length': {
                        'type': 'integer',
                        'description': 'The desired length of the password.'
                    }
                },
                'required': ['length']
            }
        }
    }

def run(args, speak_func):
    try:
        # Extract arguments with default values and type casting
        length = int(args.get('length', 12))  # Default to 12 if not provided

        # Generate a secure random password
        password = ''.join(secrets.choice(string.ascii_letters + string.digits + string.punctuation) for _ in range(length))

        # Call speak_func with the result
        speak_func(f"Generated password: {password}")

    except ValueError as e:
        speak_func(f"Error: {e}")