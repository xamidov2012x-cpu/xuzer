# Buni FAQAT o'z kompyuteringizda ishga tushiring (Render'da emas).
# pip install telethon
from telethon.sessions import StringSession
from telethon.sync import TelegramClient

api_id = int(input("API_ID: "))
api_hash = input("API_HASH: ").strip()

with TelegramClient(StringSession(), api_id, api_hash) as client:
    print("\nSESSION_STRING (hech kimga bermang!):\n")
    print(client.session.save())
