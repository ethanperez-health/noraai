import requests

API_KEY = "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"

def ask_gpt(prompt):
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json"
    }
    data = {
        "model": "openai/gpt-4o-mini",  # make sure this matches the model exactly
        "messages": [
            {"role": "system", "content": "You are a helpful therapist."},
            {"role": "user", "content": prompt}
        ]
    }

    response = requests.post(url, headers=headers, json=data)

    if response.status_code == 200:
        return response.json()["choices"][0]["message"]["content"]
    else:
        print("❌ ERROR:")
        print(response.status_code)
        print(response.json())
        return None

# Loop to keep chatting
while True:
    user_input = input("You: ")
    reply = ask_gpt(user_input)
    if reply:
        print("AI:", reply)
