# Placeholder - upgrade later if needed

class InMemoryDB:
    def __init__(self):
        self.users = {}         # userId -> user
        self.tasks = {}         # userId -> task
        self.activity_feed = [] # list of events

    def add_activity(self, event):
        self.activity_feed.insert(0, event)


db = InMemoryDB()
