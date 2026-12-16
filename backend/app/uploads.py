def issue_upload(db, storage, request, max_bytes):
    upload = db.create_upload(request.contentType)
    return {"uploadId": upload["id"], "maxBytes": max_bytes,
            "upload": storage.upload_target(upload)}
