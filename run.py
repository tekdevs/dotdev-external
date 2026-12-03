import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'api'))

from main import RobloxMemEditor

if __name__ == "__main__":
    app = RobloxMemEditor()
    app.start()