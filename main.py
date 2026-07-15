import webview
import ollama
import json
import base64
import os
import time
import pyttsx3
import speech_recognition as sr
import sqlite3

DB_FILE = 'local_ctx_store.json'



class Api:
    def _read_db(self):
        try:
            with open(DB_FILE, 'r') as f:
                data = json.load(f)
                # Ensure the basic structure exists
                if "sessions" not in data:
                    data["sessions"] = {}
                if "active_session_id" not in data:
                    data["active_session_id"] = ""
                return data
        except (FileNotFoundError, json.JSONDecodeError):
            # Return default structure if file is missing or invalid
            return {"active_session_id": "", "sessions": {}}

    def __init__(self):
        self.stop_audio = False
        self.tts_engine = pyttsx3.init()
        self.tts_engine.setProperty('rate', 160)

        self.conn = sqlite3.connect('memory.db', check_same_thread=False)
        self.conn.execute('CREATE TABLE IF NOT EXISTS objects (id TEXT PRIMARY KEY, name TEXT, desc TEXT)')
        self.conn.commit()
        
        # Initialize if the file doesn't exist
        if not os.path.exists(DB_FILE):
            self._save_db({"active_session_id": "", "sessions": {}})

    def get_object(self, name):
        cursor = self.conn.cursor()
        cursor.execute('SELECT description FROM objects WHERE name = ?', (name.lower(),))
        row = cursor.fetchone()
        return row[0] if row else None

    def register_object(self, name, description):
        cursor = self.conn.cursor()
        cursor.execute('INSERT OR REPLACE INTO objects (name, description) VALUES (?, ?)', 
                       (name.lower(), description))
        self.conn.commit()

    
    
    def stop_speaking(self):
        self.stop_audio = True
        self.tts_engine.stop() # Stops pyttsx3 immediately
        return True

    def _threaded_speak(self, text):
        self.stop_audio = False
        self.tts_engine = pyttsx3.init()
        self.tts_engine.say(text)
        self.tts_engine.runAndWait()

    def _save_db(self, data):
        with open(DB_FILE, 'w') as f:
            json.dump(data, f, indent=2)

    def get_all_sessions(self):
        db = self._read_db()
        # Returns a list of sessions with their IDs and titles
        return [{"id": sid, "title": sdata["title"]} for sid, sdata in db["sessions"].items()]

    def get_session_history(self, session_id):
        db = self._read_db()
        if session_id in db["sessions"]:
            return db["sessions"][session_id]["messages"]
        return []

    def create_new_session(self):
        db = self._read_db()
        session_id = f"session_{int(time.time())}"
        db["sessions"][session_id] = {
            "title": "New Conversation",
            "messages": []
        }
        db["active_session_id"] = session_id
        self._save_db(db)
        return {"id": session_id, "title": "New Conversation"}

    def save_chat_msg(self, session_id, user_text, ai_response):
        db = self._read_db()
        if not session_id or session_id not in db["sessions"]:
            # Fallback if no session active
            session_id = list(db["sessions"].keys())[-1] if db["sessions"] else self.create_new_session()["id"]
        
        db["sessions"][session_id]["messages"].append({"user": user_text, "ai": ai_response})
        
        # Auto-generate title after 2 turns
        messages = db["sessions"][session_id]["messages"]
        if len(messages) == 2 and db["sessions"][session_id]["title"] == "New Conversation":
            try:
                context_summary = f"User: {messages[0]['user']}\nAI: {messages[0]['ai']}\nUser: {messages[1]['user']}"
                prompt = f"Generate a short 2 to 3 word title for a conversation that starts like this. Return ONLY the title words, no quotes, no explanation:\n\n{context_summary}"
                res = ollama.chat(model='gemma3:4b', messages=[{'role': 'user', 'content': prompt}])
                generated_title = res['message']['content'].strip().replace('"', '')
                if generated_title:
                    db["sessions"][session_id]["title"] = generated_title[:30]
            except Exception as e:
                print(f"Failed to generate title: {e}")

        self._save_db(db)
        return db["sessions"][session_id]["title"]

    def process_chat(self, text):
        try:
            response = ollama.chat(
                model='gemma3:4b',
                messages=[{'role': 'user', 'content': text}],
            )
            return response['message']['content']
        except Exception as e:
            return f"Error connecting to Gemma: {str(e)}"

    # def process_vision(self, text, image_data_url):
    #     try:
    #         header, encoded = image_data_url.split(",", 1)
    #         image_data = base64.b64decode(encoded)
            
    #         temp_img_path = "temp_vision.jpg"
    #         with open(temp_img_path, "wb") as f:
    #             f.write(image_data)

            
    #         response = ollama.chat(
    #             model='qwen3.5:9b',
    #             messages=[{
    #                 'role': 'user',
    #                 'content': text,
    #                 'images': [temp_img_path]
    #             }]
    #         )
            
    #         if os.path.exists(temp_img_path):
    #             os.remove(temp_img_path)
                
    #         return response['message']['content']
    #     except Exception as e:
    #         return f"Error connecting to Llama Vision: {str(e)}"

    def process_vision(self, text, image_data_url):
        header, encoded = image_data_url.split(",", 1)
        image_data = base64.b64decode(encoded)
            
        temp_img_path = "temp_vision.jpg"
        with open(temp_img_path, "wb") as f:
            f.write(image_data)

        # 1. First, ask the Vision Model to identify the object
        analysis = ollama.chat(
            model='qwen3.5:9b',
            messages=[{'role': 'user', 'content': "Identify the object in this image and provide a very short name and description in JSON format like {'name': '...', 'desc': '...'}", 'images': [temp_img_path]}]
        )
        
        # Parse the AI response (Assuming simple JSON response)
        # Note: You might need to add logic to strip markdown code blocks if the AI returns ```json ... ```
        try:
            import json
            data = json.loads(analysis['message']['content'].replace("```json", "").replace("```", ""))
            obj_name = data['name']
            obj_desc = data['desc']
        except:
            return "I couldn't identify the object."

        # 2. GET_OBJECT: Check if we know it
        saved_desc = self.get_object(obj_name)
        
        if os.path.exists(temp_img_path):
            os.remove(temp_img_path)
        

        if saved_desc:
            # We know it! Add memory context to the response
            return f"I recognize this! It's your {obj_name}. {saved_desc}"
        else:
            # It's new! REGISTER_OBJECT
            self.register_object(obj_name, obj_desc)
            return f"This is a {obj_name}. I've remembered it for next time!"
        
        

    def speak_out(self, text):
        self.tts_engine.say(text)
        self.tts_engine.runAndWait()
        return True

    def listen_to_mic(self):
        recognizer = sr.Recognizer()
        with sr.Microphone() as source:
            try:
                recognizer.adjust_for_ambient_noise(source, duration=0.8)
                audio = recognizer.listen(source, timeout=4, phrase_time_limit=5)
                text = recognizer.recognize_google(audio)
                return text
            except Exception as e:
                return f"Microphone error: {str(e)}"

if __name__ == '__main__':
    api = Api()
    webview.create_window('Local Voice Assistant', 'index.html', js_api=api, width=1100, height=750)
    webview.start()