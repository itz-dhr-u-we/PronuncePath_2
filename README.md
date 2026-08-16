# PronouncePath
PronouncePath is a full-stack gamified web application designed to help users improve their pronunciation, speech fluency, and phonetics. Built with a modern tech stack, it evaluates real-time microphone recordings against target sentences, tracks user progression through tiers, and provides detailed word-by-word feedback.


# Key Features
1. Cloud-Powered Speech Recognition: Integrates Hugging Face's serverless `whisper-large-v3-turbo` model for fast, accurate transcriptions without heavy local RAM overhead.
2. Phonetic Pronunciation Breakdown: Compares target text against spoken audio word-for-word using `g2p_en` (Grapheme-to-Phoneme) and IPA (International Phonetic Alphabet) matching.
3. Gamified Tier Progression: Unlock higher difficulty tiers (Beginner -> Intermediate -> Advanced) as you earn XP.
4. Dynamic Sentence Fetching: Pulls live sentences from public quote APIs with robust offline local fallbacks.
5. Persistent Progress Tracking: Full SQLite database integration storing user attempt history, scores, and tier progression.
6. Fully Responsive UI: Clean modern dashboard built with React, optimized for both desktop and mobile viewports.

---

# Tech Stack
1. Backend: FastAPI, Python, SQLAlchemy, SQLite, Hugging Face Hub / `requests`, `g2p_en`, `passlib`
2. Frontend: React, Axios, HTML5 MediaRecorder API, CSS Grid/Flexbox

---

# Note:
Because this is hosted on a free-tier cloud instance, the backend may take up to 30 seconds to wake up on the very first request if it has been inactive.