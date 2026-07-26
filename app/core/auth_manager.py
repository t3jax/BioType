import os
from dotenv import load_dotenv
from supabase import create_client, Client

class AuthManager:
    def __init__(self):
        load_dotenv()  # Load environment variables from .env
        self.url = os.environ.get("SUPABASE_URL", "")
        self.key = os.environ.get("SUPABASE_KEY", "")
        self.supabase: Client | None = None
        self.session = None

        if self.url and self.key:
            try:
                self.supabase = create_client(self.url, self.key)
            except Exception as e:
                print(f"[AuthManager] Failed to initialize Supabase client: {e}")

    @property
    def is_configured(self) -> bool:
        return self.supabase is not None

    @property
    def is_authenticated(self) -> bool:
        return self.session is not None

    def sign_up(self, email: str, password: str):
        if not self.is_configured:
            return {"error": "Supabase not configured"}
        try:
            res = self.supabase.auth.sign_up({"email": email, "password": password})
            self.session = res.session
            return {"user": res.user, "error": None}
        except Exception as e:
            return {"error": str(e)}

    def log_in(self, email: str, password: str):
        if not self.is_configured:
            return {"error": "Supabase not configured"}
        try:
            res = self.supabase.auth.sign_in_with_password({"email": email, "password": password})
            self.session = res.session
            return {"user": res.user, "error": None}
        except Exception as e:
            return {"error": str(e)}

    def log_out(self):
        if self.is_configured:
            try:
                self.supabase.auth.sign_out()
            except Exception:
                pass
        self.session = None

    def get_profile(self):
        if not self.is_authenticated:
            return {}
        try:
            res = self.supabase.auth.get_user()
            if res and res.user:
                return res.user.user_metadata or {}
        except Exception:
            pass
        return {}

    def update_profile(self, data: dict):
        if not self.is_authenticated:
            return False
        try:
            self.supabase.auth.update_user({"data": data})
            return True
        except Exception as e:
            print(f"[AuthManager] Profile Update Error: {e}")
            return False
