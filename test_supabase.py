import os
from dotenv import load_dotenv
from supabase import create_client, Client

def test_supabase_connection():
    load_dotenv()
    url = os.environ.get("SUPABASE_URL", "")
    key = os.environ.get("SUPABASE_KEY", "")

    if not url or not key:
        print("ERROR: SUPABASE_URL or SUPABASE_KEY is missing from .env")
        return

    print(f"URL: {url}")
    print(f"Key length: {len(key)}")
    
    try:
        supabase: Client = create_client(url, key)
        # Attempt a basic auth request or table list to verify the key
        print("Client initialized successfully.")
        
        # Test anonymous connection by getting a non-existent table (should return empty or error gracefully, not auth error)
        try:
            res = supabase.table("test_table_connection").select("*").limit(1).execute()
            print("Successfully communicated with Supabase REST API!")
        except Exception as api_err:
            if "relation \"public.test_table_connection\" does not exist" in str(api_err):
                 print("Successfully communicated with Supabase! (Table missing error is expected and means auth works)")
            else:
                 print(f"API connection error: {api_err}")
                 
    except Exception as e:
        print(f"Failed to initialize Supabase client: {e}")

if __name__ == "__main__":
    test_supabase_connection()
