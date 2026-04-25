import customtkinter as ctk
from typing import Callable, Dict, Any

class AuthUI:
    def __init__(self, auth_manager, on_login_success: Callable):
        self.auth_manager = auth_manager
        self.on_login_success = on_login_success
        
        # Configure CustomTkinter appearance
        ctk.set_appearance_mode("Dark")
        ctk.set_default_color_theme("blue")
        
        self.root = ctk.CTk()
        self.root.title("BioType — Authentication")
        self.root.geometry("400x500")
        self.root.resizable(False, False)
        
        # Center the window
        self.root.eval('tk::PlaceWindow . center')
        
        self._build_ui()

    def _build_ui(self):
        # Frame
        self.frame = ctk.CTkFrame(master=self.root)
        self.frame.pack(pady=20, padx=40, fill="both", expand=True)

        # Title
        self.label = ctk.CTkLabel(master=self.frame, text="Welcome to BioType", font=("Roboto", 24, "bold"))
        self.label.pack(pady=30, padx=10)

        # Mode selector (Login vs Signup)
        self.mode = "login"
        self.mode_switch = ctk.CTkSegmentedButton(master=self.frame, values=["Login", "Sign Up"], command=self._switch_mode)
        self.mode_switch.pack(pady=10, padx=10)
        self.mode_switch.set("Login")

        # Inputs
        self.entry_email = ctk.CTkEntry(master=self.frame, placeholder_text="Email", width=250)
        self.entry_email.pack(pady=12, padx=10)

        self.entry_password = ctk.CTkEntry(master=self.frame, placeholder_text="Password", show="*", width=250)
        self.entry_password.pack(pady=12, padx=10)

        # Submit Button
        self.btn_submit = ctk.CTkButton(master=self.frame, text="Login", command=self._submit, width=250)
        self.btn_submit.pack(pady=20, padx=10)

        # Error label
        self.lbl_error = ctk.CTkLabel(master=self.frame, text="", text_color="red", wraplength=300)
        self.lbl_error.pack(pady=5, padx=10)

    def _switch_mode(self, value):
        self.mode = value.lower()
        if self.mode == "login":
            self.btn_submit.configure(text="Login")
        else:
            self.btn_submit.configure(text="Sign Up")
        self.lbl_error.configure(text="")

    def _submit(self):
        email = self.entry_email.get()
        password = self.entry_password.get()

        if not email or not password:
            self.lbl_error.configure(text="Please fill in all fields")
            return

        self.btn_submit.configure(state="disabled", text="Processing...")
        self.root.update()

        if self.mode == "login":
            res = self.auth_manager.log_in(email, password)
        else:
            res = self.auth_manager.sign_up(email, password)

        if res.get("error"):
            # Supabase returns error objects sometimes that need to be parsed
            error_msg = res["error"]
            if "Invalid login credentials" in str(error_msg):
                self.lbl_error.configure(text="Invalid credentials")
            else:
                self.lbl_error.configure(text=str(error_msg))
            self.btn_submit.configure(state="normal", text="Login" if self.mode == "login" else "Sign Up")
        else:
            self.lbl_error.configure(text="Success!", text_color="green")
            self.root.after(1000, self._finish_login)

    def _finish_login(self):
        self.root.destroy()
        self.on_login_success()

    def run(self):
        # If Supabase is not configured, warn the user but let them skip for offline mode?
        if not self.auth_manager.is_configured:
            self.lbl_error.configure(text="Warning: .env missing credentials.\nRunning in Offline Mode.")
            self.btn_submit.configure(text="Continue Offline", command=self._finish_login)
        self.root.mainloop()
