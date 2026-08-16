from dotenv import load_dotenv
import os
dotenv_path = os.path.join(os.path.dirname(__file__), "..", ".env")
load_dotenv(dotenv_path=dotenv_path)
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Depends, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from passlib.context import CryptContext
from pydantic import BaseModel
from g2p_en import G2p
import io
import numpy as np
import random
import urllib.request
import json
import ssl
import requests
from difflib import SequenceMatcher
from huggingface_hub import InferenceClient
import base64
from backend.database import engine, Base, get_db
from backend.models import User
from typing import Optional


# Initialize FastAPI App
app = FastAPI(title="PronouncePath API", version="1.0")
import nltk

# Automatically download required NLTK data packages on startup
try:
    nltk.data.find('taggers/averaged_perceptron_tagger_eng')
except LookupError:
    nltk.download('averaged_perceptron_tagger_eng')

try:
    nltk.data.find('tokenizers/punkt')
except LookupError:
    nltk.download('punkt')
    
# Setup CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize G2P & Lightweight Cloud Inference Client (Zero local PyTorch RAM usage!)
g2p = G2p()
client = InferenceClient(
    model="openai/whisper-large-v3-turbo", token=os.getenv("HF_TOKEN")
)

# Create database tables automatically on startup
Base.metadata.create_all(bind=engine)

pwd_context = CryptContext(schemes=["sha256_crypt"], deprecated="auto")

# Pydantic Request Schemas
class UserCreate(BaseModel):
    username: str
    password: str

class UserLogin(BaseModel):
    username: str
    password: str

class ProgressUpdate(BaseModel):
    username: str
    tier: str = "Beginner"
    earned_xp: Optional[int] = 10
    score: Optional[float] = 0.0
    sentence: Optional[str] = ""
    duration: Optional[float] = 0.0


@app.get("/")
def home():
    return {"message": "PronouncePath API is running successfully!"}


@app.post("/signup")
def sign_up(user_data: UserCreate, db: Session = Depends(get_db)):
    existing_user = db.query(User).filter(User.username == user_data.username).first()
    if existing_user:
        raise HTTPException(status_code=400, detail="Username already registered")
    
    hashed_pw = pwd_context.hash(user_data.password)
    new_user = User(username=user_data.username, hashed_password=hashed_pw)
    
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    
    return {"message": "User created successfully", "username": new_user.username}

@app.post("/login")
def login(user_data: UserLogin, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == user_data.username).first()
    if not user or not pwd_context.verify(user_data.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Invalid username or password")
    
    # Ensure tier unlocks are re-verified on login based on persisted XP
    if user.beginner_xp >= 500 and user.current_tier == "Beginner":
        user.current_tier = "Intermediate"
    elif user.intermediate_xp >= 1200 and user.current_tier == "Intermediate":
        user.current_tier = "Advanced"
    db.commit()
    db.refresh(user)

    return {
        "message": "Login successful", 
        "username": user.username, 
        "current_tier": user.current_tier, 
        "xp": user.xp,
        "beginner_xp": user.beginner_xp,
        "intermediate_xp": user.intermediate_xp,
        "advanced_xp": user.advanced_xp
    }

@app.post("/update-progress")
def update_progress(data: ProgressUpdate, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == data.username).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    # Handle potential null values coming from the frontend payload safely
    earned_xp = data.earned_xp if data.earned_xp is not None else 10
    score = data.score if data.score is not None else 0.0
    duration = data.duration if data.duration is not None else 0.0
    current_tier = data.tier if data.tier else user.current_tier

    # save the attempt to history
    from backend.models import AttemptHistory
    new_attempt = AttemptHistory(
        user_id=user.id,
        tier=current_tier,
        sentence=data.sentence,
        score=data.score,
        duration=data.duration
    )
    db.add(new_attempt)

    # adding to total_xp and tier based xp
    user.xp += earned_xp
    if data.tier == "Beginner":
        user.beginner_xp += earned_xp
    elif data.tier == "Intermediate":
        user.intermediate_xp += earned_xp
    elif data.tier == "Advanced":
        user.advanced_xp += earned_xp
        
    # checks to unlock
    if user.beginner_xp >= 500 and user.current_tier == "Beginner":
        user.current_tier = "Intermediate"
    elif user.intermediate_xp >= 1200 and user.current_tier == "Intermediate":
        user.current_tier = "Advanced"
        
    db.commit()
    db.refresh(user)
    
    return {
        "xp": user.xp,
        "current_tier": user.current_tier,
        "beginner_xp": user.beginner_xp,
        "intermediate_xp": user.intermediate_xp,
        "advanced_xp": user.advanced_xp
    }

@app.get("/history/{username}")
def get_user_history(username: str, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == username).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    # Querying all attempts of the user, ordered by most recent first
    from backend.models import AttemptHistory
    attempts = db.query(AttemptHistory).filter(AttemptHistory.user_id == user.id).order_by(AttemptHistory.timestamp.desc()).all()
    
    return [
        {
            "id": a.id,
            "tier": a.tier,
            "sentence": a.sentence,
            "score": a.score,
            "duration": a.duration,
            "timestamp": a.timestamp.strftime("%Y-%m-%d %H:%M")
        }
        for a in attempts
    ]

@app.get("/get-random-sentence")
def get_random_sentence(tier: str = "Beginner"):
    length_params = {
        "Beginner": {"min": 40, "max": 80},
        "Intermediate": {"min": 100, "max": 200},
        "Advanced": {"min": 250, "max": 400}
    }
    
    params = length_params.get(tier, length_params["Beginner"])
    
    try:
        # Using a reliable public quotes API that bypasses restrictive campus DNS blocks
        response = requests.get("https://dummyjson.com/quotes/random", timeout=5)
        if response.status_code == 200:
            data = response.json()
            sentence = data.get("quote", "The quick brown fox jumps over the lazy dog.")
            author = data.get("author", "Unknown")
            
            return {
                "sentence": sentence,
                "focus": f"{tier} Level • Live Quote by {author}"
            }
    except Exception as e:
        print("Primary quote API failed, trying secondary endpoint:", e)

    # Secondary online fallback mirror (ZenQuotes)
    try:
        response = requests.get("https://zenquotes.io/api/random", timeout=5)
        if response.status_code == 200:
            data = response.json()
            if isinstance(data, list) and len(data) > 0:
                sentence = data[0].get("q", "Practice makes perfect.")
                author = data[0].get("a", "Unknown")
                return {
                    "sentence": sentence,
                    "focus": f"{tier} Level • Live Quote by {author}"
                }
    except Exception as secondary_err:
        print("Secondary quote API also failed:", secondary_err)
        print("Internet fetch failed, falling back to local tier pool:", e)
        tier_fallbacks = {
            "Beginner": [
                {"sentence": "The rain in Spain stays mainly in the plain.", "focus": "Beginner Vowels • Clear Articulation"},
                {"sentence": "A quick brown fox jumps over the lazy dog.", "focus": "Beginner Consonants • Alphabet Practice"},
                {"sentence": "She sells seashells down by the seashore.", "focus": "Beginner Sibilants • 'Sh' Sound"}
            ],
            "Intermediate": [
                {"sentence": "Specific Pacific traffic statistics can become quite problematic during rush hour.", "focus": "Intermediate Multisyllabic • Plosives"},
                {"sentence": "Photography requires patience, precision, and a profound passion for perspective.", "focus": "Intermediate Fricatives • 'Ph' and 'Th'"},
                {"sentence": "Innovation distinguishes between a leader and a follower in modern technology.", "focus": "Intermediate Rhythm • Professional Flow"}
            ],
            "Advanced": [
                {"sentence": "Pad pended plummet plummeting punctuated by particulate particles penetrating deep subterranean layers.", "focus": "Advanced Consonants • Rapid Plosive Control"},
                {"sentence": "The sixth sick sheik's sixth sheep's sick evaluation requires exceptional oral articulation.", "focus": "Advanced Articulation • Complex Tongue Twister"},
                {"sentence": "Hierarchical polymorphism facilitates robust architectural scalability across distributed systems.", "focus": "Advanced Technical • Multisyllabic Flow"}
            ]
        }
        fallback_pool = tier_fallbacks.get(tier, tier_fallbacks["Beginner"])
        
        return random.choice(fallback_pool)


@app.post("/evaluate-speech")
async def evaluate_speech(
    audio: UploadFile = File(...),
    target_text: str = Form(...)
):
    try:
        audio_bytes = await audio.read()

        if not audio_bytes or len(audio_bytes) < 100:
            raise HTTPException(
                status_code=400, detail="Audio file is empty or too short."
            )
        api_url = "https://router.huggingface.co/hf-inference/models/openai/whisper-large-v3-turbo"
        headers = {
            "Authorization": f"Bearer {os.getenv('HF_TOKEN')}",
            "Content-Type": "audio/webm"  # Explicit content-type header fixes the "None" content type error
        }

        transcription = ""

        try:
            # Pass raw bytes directly to the InferenceClient
            res = requests.post(api_url, headers=headers, data=audio_bytes, timeout=30)
            response_data = res.json()
            
            if isinstance(response_data, dict) and "error" in response_data:
                error_msg = response_data["error"]
                if "is currently loading" in str(error_msg):
                    raise HTTPException(status_code=503, detail="Model is warming up on Hugging Face. Please try again in 10 seconds.")
                raise HTTPException(status_code=500, detail=f"HF Model Error: {error_msg}")

            if isinstance(response_data, list) and len(response_data) > 0:
                transcription = response_data[0].get("text", "").lower()
            elif isinstance(response_data, dict):
                transcription = response_data.get("text", "").lower()
            else:
                transcription = str(response_data).lower()

        except requests.exceptions.RequestException as net_err:
            print("Hugging Face API Network Error:", str(net_err))
            raise HTTPException(
                status_code=502,
                detail=f"Network connection to Hugging Face failed: {str(net_err)}"
            )

        if not transcription or len(transcription.strip()) == 0:
            raise HTTPException(
                status_code=400,
                detail="No speech detected! Please speak clearly into your microphone.",
            )

        # Your exact SequenceMatcher & G2P phonetic breakdown engine
        words = target_text.split()
        recognized_words = transcription.split()
        
        clean_target_words = ["".join(filter(str.isalnum, w)).lower() for w in words]
        clean_rec_words = ["".join(filter(str.isalnum, w)).lower() for w in recognized_words]

        matcher = SequenceMatcher(None, clean_target_words, clean_rec_words)
        
        word_breakdown = []
        matched_count = 0
        matched_target_indices = set()
        match_mapping = {}
        
        # Compare each target word directly against recognized words sequentially
        for i, t_word in enumerate(clean_target_words):
            t_phonemes = g2p(words[i])
            target_ipa = " ".join(t_phonemes)
            
            is_matched = False
            matched_r_idx = -1
            
            for j, r_word in enumerate(clean_rec_words):
                if j in match_mapping.values():
                    continue  # Skip already matched recognized words
                
                r_phonemes = g2p(recognized_words[j] if j < len(recognized_words) else r_word)
                
                # Strict condition: Must be exact match or have high phonetic similarity (>80% overlap)
                common_phonemes = len(set(t_phonemes).intersection(set(r_phonemes)))
                phoneme_ratio = common_phonemes / max(len(t_phonemes), 1)
                
                if t_word == r_word or phoneme_ratio >= 0.8:
                    is_matched = True
                    matched_r_idx = j
                    match_mapping[i] = j
                    break

            rec_word = ""
            recognized_ipa = ""
            
            if is_matched and matched_r_idx < len(recognized_words):
                rec_word = recognized_words[matched_r_idx]
                recognized_ipa = " ".join(g2p(rec_word))
                matched_target_indices.add(i)
                matched_count += 1
            else:
                # FIX: Instead of hiding what was said, grab the word spoken at index i (if available) 
                # so mispronounced words show their actual spoken phonetics!
                if i < len(recognized_words):
                    rec_word = recognized_words[i]
                    recognized_ipa = " ".join(g2p(rec_word))
                else:
                    rec_word = "(missed)"
                    recognized_ipa = "-"

            word_breakdown.append({
                "word": words[i],
                "recognized_word": rec_word,
                "status": "green" if is_matched else "red",
                "target_ipa": target_ipa,
                "recognized_ipa": recognized_ipa
            })

        ratio = (matched_count / max(len(words), 1)) * 100
        
        audio_duration_seconds = max(2.0, round(len(audio_bytes) / 25000.0, 2))
        overall_score = round(min(100.0, max(2.0, ratio)), 1)
        
        pacing_feedback = "Great pronunciation and clear enunciation!"
        if ratio < 50:
            pacing_feedback = "Some words were missed or unclearly enunciated. Try speaking a bit slower!"

        return {
            "overall_score": overall_score,
            "word_breakdown": word_breakdown,
            "recognized_text": transcription,
            "feedback": pacing_feedback,
            "duration_seconds": audio_duration_seconds,
        }
    except HTTPException as he:
        raise he
    except Exception as e:
        print("Error processing speech evaluation:", str(e))
        raise HTTPException(status_code=500, detail=str(e) or "Internal server error during speech processing.")
    finally:
        print("Speech evaluation request completed for target text.")