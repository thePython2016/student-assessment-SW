import io
import logging
import re

from django.shortcuts import get_object_or_404
from openai import RateLimitError
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from course.models import Course
from .ai import MAX_SOURCE_CHARS, clean_item, generate_questions
from .models import QuestionBank
from .serializers import QuestionSerializer

logger = logging.getLogger(__name__)

VALID_TYPES = ("MCQ", "True/False", "Short answer")
VALID_DIFFICULTIES = ("Easy", "Medium", "Hard")
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB


def course_label(course):
    """Return the course's display name whatever the field is called."""
    for field in ("course_name", "name", "title"):
        value = getattr(course, field, None)
        if value:
            return str(value)
    return str(course)


def read_upload(f):
    """Return plain text from a PDF or .docx upload."""
    name = f.name.lower()
    data = io.BytesIO(f.read())

    if name.endswith(".pdf"):
        from pypdf import PdfReader
        reader = PdfReader(data)
        if reader.is_encrypted:
            raise ValueError("This PDF is password protected.")
        return "\n".join((page.extract_text() or "") for page in reader.pages)

    if name.endswith(".docx"):
        from docx import Document
        doc = Document(data)
        parts = [p.text for p in doc.paragraphs]
        for table in doc.tables:
            for row in table.rows:
                parts.append(" | ".join(c.text for c in row.cells))
        return "\n".join(parts)

    raise ValueError("Only PDF and .docx files are supported.")


class QuestionBankViewSet(viewsets.ModelViewSet):
    serializer_class = QuestionSerializer

    def get_queryset(self):
        qs = QuestionBank.objects.all()
        course_id = self.request.query_params.get("courseId")
        if course_id:
            qs = qs.filter(course_id=course_id)
        return qs

    # ---------- Read text from a PDF / Word file ----------
    # POST /question-bank/extract-text   (multipart, field name: file)
    @action(detail=False, methods=["post"], url_path="extract-text", parser_classes=[MultiPartParser])
    def extract_text(self, request):
        f = request.FILES.get("file")
        if not f:
            return Response({"error": "No file uploaded."}, status=400)
        if f.size > MAX_UPLOAD_BYTES:
            return Response({"error": "That file is too large (max 10 MB)."}, status=400)

        try:
            text = read_upload(f)
        except ValueError as e:
            return Response({"error": str(e)}, status=400)
        except Exception:
            logger.exception("Could not read upload")
            return Response({"error": "Could not read this file. It may be damaged."}, status=400)

        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        if not text:
            return Response(
                {"error": "No text found. If this is a scanned PDF (images only), copy the text by hand."},
                status=400,
            )

        return Response({
            "text": text[:MAX_SOURCE_CHARS],
            "truncated": len(text) > MAX_SOURCE_CHARS,
        })

    # ---------- AI: step 1, generate drafts (NOT saved) ----------
    # POST /question-bank/ai-generate
    # body: {courseId, topic, type, difficulty, count, notes, sourceText (optional)}
    @action(detail=False, methods=["post"], url_path="ai-generate")
    def ai_generate(self, request):
        d = request.data
        course = get_object_or_404(Course, id=d.get("courseId"))
        # TODO: check request.user is allowed to manage this course

        qtype = d.get("type", "MCQ")
        difficulty = d.get("difficulty", "Easy")
        topic = (d.get("topic") or "").strip()
        source_text = (d.get("sourceText") or "").strip()

        if qtype not in VALID_TYPES:
            return Response({"error": "Invalid type"}, status=400)
        if difficulty not in VALID_DIFFICULTIES:
            return Response({"error": "Invalid difficulty"}, status=400)
        # topic is only required when there are no notes
        if not source_text and not topic:
            return Response({"error": "Topic is required"}, status=400)

        try:
            count = max(1, min(int(d.get("count", 5)), 20))  # cap to control cost
            drafts = generate_questions(
                course_label(course), topic, difficulty, count, qtype,
                notes=d.get("notes", ""), source_text=source_text,
            )
        except ValueError as e:
            # e.g. notes too short or too long
            return Response({"error": str(e)}, status=400)
        except RateLimitError:
            logger.warning("Gemini quota exceeded")
            return Response(
                {"error": "The AI daily limit has been reached. Please try again later."},
                status=429,
            )
        except Exception:
            logger.exception("AI generation failed")  # full traceback in the runserver terminal
            return Response({"error": "AI generation failed, try again."}, status=502)

        if not drafts:
            return Response({"error": "The AI returned no usable questions. Please try again."}, status=502)

        return Response({"drafts": drafts})

    # ---------- AI: step 2, save the drafts the teacher approved ----------
    # POST /question-bank/ai-save
    # body: {courseId, questions: [...]}
    @action(detail=False, methods=["post"], url_path="ai-save")
    def ai_save(self, request):
        course = get_object_or_404(Course, id=request.data.get("courseId"))
        # TODO: same ownership check as above

        objs = []
        for q in request.data.get("questions", []):
            qtype = q.get("type", "MCQ")
            if qtype not in VALID_TYPES:
                continue
            item = clean_item(q, qtype)  # re-validate, never trust the client
            if not item:
                continue
            difficulty = q.get("difficulty", "Easy")
            if difficulty not in VALID_DIFFICULTIES:
                difficulty = "Easy"
            try:
                marks = max(1, int(q.get("marks", 1)))
            except (TypeError, ValueError):
                marks = 1
            objs.append(QuestionBank(
                course=course,
                text=item["text"],
                options=item["options"],
                answer=item["answer"],
                topic=(q.get("topic") or "")[:100],
                difficulty=difficulty,
                type=qtype,
                marks=marks,
            ))

        if not objs:
            return Response({"error": "No valid questions to save."}, status=400)

        QuestionBank.objects.bulk_create(objs)
        return Response({"saved": len(objs)}, status=201)