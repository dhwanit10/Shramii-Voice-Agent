# MongoDB query: all cases sent to a human

Every handoff is one document in the `human_handoff_cases` collection. Run these in `mongosh` or
MongoDB Compass, in the `shramii` database.

All cases, urgent first and then oldest first:

```javascript
db.human_handoff_cases.find({}).sort({ priority: -1, created_at: 1 })
```

`priority: -1` puts `urgent` before `normal`, because it is later in the alphabet.

Only cases nobody has picked up yet:

```javascript
db.human_handoff_cases.find({ status: "pending" }).sort({ priority: -1, created_at: 1 })
```

The application runs the same query in `find_human_cases()` in `app/db/mongo.py`.
