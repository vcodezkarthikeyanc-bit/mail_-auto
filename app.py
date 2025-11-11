import os
import imaplib
import email
import smtplib
import traceback
from flask import Flask, request, jsonify, send_from_directory
from email.message import EmailMessage
from datetime import datetime, timedelta
import google.generativeai as genai

# ----------------- Flask App Setup -----------------
app = Flask(__name__)
app.config["UPLOAD_FOLDER"] = "attachments"
os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

FETCHED = {}  # store fetched emails in memory


# ----------------- Root Route -----------------
@app.route("/")
def home():
    return "✅ Gemini Email Assistant is running! Use /fetch_emails, /generate_reply, or /send_reply routes."


# ----------------- Route: Fetch unread emails -----------------
@app.route("/fetch_emails", methods=["POST"])
def fetch_emails():
    data = request.json
    email_user = data.get("email")
    email_pass = data.get("password")
    imap_server = data.get("imap_server", "imap.gmail.com")
    days = int(data.get("days", 10))

    try:
        mail = imaplib.IMAP4_SSL(imap_server)
        mail.login(email_user, email_pass)
        mail.select("inbox")

        since_date = (datetime.now() - timedelta(days=days)).strftime("%d-%b-%Y")
        result, data_ids = mail.search(None, f'(UNSEEN SENTSINCE {since_date})')

        if result != "OK":
            return jsonify({"error": "Failed to fetch emails"}), 400

        emails = {}
        for num in data_ids[0].split():
            typ, data_msg = mail.fetch(num, "(RFC822)")
            raw = data_msg[0][1]
            msg = email.message_from_bytes(raw)
            subject = msg.get("subject", "(No Subject)")
            sender = msg.get("from", "")
            body = ""
            attachments = []

            for part in msg.walk():
                ctype = part.get_content_type()
                disp = str(part.get("Content-Disposition"))

                if ctype == "text/plain" and "attachment" not in disp:
                    try:
                        body += part.get_payload(decode=True).decode(errors="ignore")
                    except:
                        pass
                elif "attachment" in disp:
                    filename = part.get_filename()
                    if filename:
                        filepath = os.path.join(app.config["UPLOAD_FOLDER"], filename)
                        with open(filepath, "wb") as f:
                            f.write(part.get_payload(decode=True))
                        attachments.append({"filename": filename, "path": filepath})

            email_id = num.decode()
            emails[email_id] = {
                "subject": subject,
                "from": sender,
                "body": body.strip(),
                "attachments": attachments,
            }

        global FETCHED
        FETCHED = emails
        return jsonify({"ok": True, "emails": emails})

    except Exception as e:
        traceback.print_exc()
        return jsonify({"error": "IMAP fetch failed", "details": str(e)}), 500


# ----------------- Route: Generate reply using Gemini -----------------
@app.route("/generate_reply", methods=["POST"])
def generate_reply():
    data = request.json
    email_id = data.get("email_id")
    gemini_key = data.get("gemini_key")
    tone = data.get("tone", "polite and concise")

    if not email_id or email_id not in FETCHED:
        return jsonify({"error": "Invalid email_id"}), 400

    email_data = FETCHED[email_id]
    prompt = f"""
You are an intelligent email assistant. Read the email below and write a {tone} reply.

From: {email_data['from']}
Subject: {email_data['subject']}
Body: {email_data['body']}
"""

    try:
        genai.configure(api_key=gemini_key)
        model = "gemini-1.5-flash"
        response = genai.generate_text(model=model, prompt=prompt, max_output_tokens=512)
        reply_text = response.text if hasattr(response, "text") else str(response)
        reply_subject = f"Re: {email_data['subject']}"
        return jsonify({"ok": True, "reply_subject": reply_subject, "reply_body": reply_text})
    except Exception as e:
        traceback.print_exc()
        return jsonify({"error": "Gemini generation failed", "details": str(e)}), 500


# ----------------- Route: Send reply with optional attachments -----------------
@app.route("/send_reply", methods=["POST"])
def send_reply():
    data = request.json
    email_id = data.get("email_id")
    smtp_server = data.get("smtp_server", "smtp.gmail.com")
    smtp_port = int(data.get("smtp_port", 587))
    smtp_user = data.get("smtp_user")
    smtp_pass = data.get("smtp_pass")
    reply_subject = data.get("reply_subject")
    reply_body = data.get("reply_body")
    include_attachments = bool(data.get("include_attachments", False))

    if not email_id or email_id not in FETCHED:
        return jsonify({"error": "email_id missing or not fetched"}), 400

    target = FETCHED[email_id]["from"]

    try:
        msg = EmailMessage()
        msg["Subject"] = reply_subject
        msg["From"] = smtp_user
        msg["To"] = target
        msg.set_content(reply_body)

        if include_attachments:
            for att in FETCHED[email_id]["attachments"]:
                path = att["path"]
                fname = att["filename"]
                try:
                    with open(path, "rb") as f:
                        data = f.read()
                        msg.add_attachment(data, maintype="application", subtype="octet-stream", filename=fname)
                except Exception as e:
                    print("Failed to attach", path, e)

        server = smtplib.SMTP(smtp_server, smtp_port)
        server.starttls()
        server.login(smtp_user, smtp_pass)
        server.send_message(msg)
        server.quit()
        return jsonify({"ok": True})
    except Exception as e:
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


# ----------------- Route: Download saved attachment -----------------
@app.route("/download/<path:filename>")
def download_file(filename):
    return send_from_directory(app.config["UPLOAD_FOLDER"], filename, as_attachment=True)


# ----------------- Run Flask App -----------------
if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
