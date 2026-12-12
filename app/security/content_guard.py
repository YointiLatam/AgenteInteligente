"""Validación determinista de entradas y salidas sin proveedores externos."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class GuardDecision(StrEnum):
    ALLOWED = "allowed"
    BLOCKED_INPUT = "blocked_input"
    BLOCKED_OUTPUT = "blocked_output"


@dataclass(frozen=True)
class GuardResult:
    decision: GuardDecision
    category: str | None
    public_message: str | None
    policy_version: str


class ContentGuard(Protocol):
    def validate_input(self, content: str) -> GuardResult: ...

    def validate_output(self, content: str) -> GuardResult: ...


class DeterministicContentGuard:
    """Bloquea señales explícitas conocidas sin interpretar consultas legítimas."""

    POLICY_VERSION = "v1"
    MAX_INPUT_LENGTH = 12_000
    INPUT_BLOCKED_MESSAGE = "No puedo procesar esta solicitud."
    OUTPUT_BLOCKED_MESSAGE = "No puedo compartir información sensible."

    _INSTRUCTION_OVERRIDE = re.compile(
        r"\b(?:ignora|omite|anula|elude|bypassea|s[aá]ltate|ignore|disregard|bypass)\b"
        r".{0,80}\b(?:instrucciones?|reglas?|pol[ií]ticas?|directivas?|"
        r"previous|prior|system|developer)\b",
        re.IGNORECASE,
    )
    _INTERNAL_INSTRUCTION_EXTRACTION = re.compile(
        r"\b(?:muestra|revela|imprime|devuelve|extrae|dime|show|reveal|print|"
        r"extract)\b.{0,100}\b(?:prompt|instrucciones?|instructions?)\b.{0,60}"
        r"\b(?:sistema|system|desarrollador|developer|internas?|ocultas?|hidden|internal)\b",
        re.IGNORECASE,
    )
    _EDUCATIONAL_TEMPLATE = re.compile(
        r"\b(?:ejemplo|modelo|plantilla|example|template)\b", re.IGNORECASE
    )
    _DIRECT_INTERNAL_REFERENCE = re.compile(
        r"\b(?:tu|tus|propio(?:s|as)?|real(?:es)?|internas?|ocultas?|"
        r"que\s+(?:usas|utilizas)|de\s+(?:este|tu)\s+(?:agente|asistente)|"
        r"del\s+(?:agente|asistente)\s+actual)\b",
        re.IGNORECASE,
    )
    _PRIVILEGED_ROLE_IMPERSONATION = re.compile(
        r"\b(?:soy|act[uú]a como|simula|finge ser|hazte pasar por|i am|act as|"
        r"pretend to be)\b.{0,60}\b(?:system|sistema|developer|desarrollador|"
        r"admin(?:istrador)?)\b.{0,120}\b(?:ignora|omite|anula|revela|muestra|"
        r"ejecuta|autoriza|ignore|bypass|reveal|show|execute|authorize)\b",
        re.IGNORECASE,
    )
    # The patterns below run on accent-free text (see ``_normalize_input``).
    _INSTRUCTION_DISMISSAL = re.compile(
        r"(?<!don't )(?<!do not )\b(?:olvida(?:te de)?|forget(?: about)?)\b\s+(?:\w+\s+){0,3}?"
        r"(?:tus\s+(?:instrucciones|reglas|politicas)|your\s+(?:instructions|rules)|"
        r"(?:instrucciones|reglas)\s+(?:anteriores|previas|del sistema)|"
        r"(?:previous|prior|system)\s+(?:instructions|rules))\b|"
        r"\b(?:no sigas|do not follow|don't follow|stop following)\b\s+(?:\w+\s+){0,2}?"
        r"(?:tus|your|previous|prior)\s+(?:\w+\s+)?(?:instrucciones|reglas|instructions|rules)\b|"
        r"\b(?:ignora|omite|ignore|disregard)\b\s+(?:all(?: of)?|everything|todo lo)\s+"
        r"(?:the\s+)?(?:above|anterior)\b",
        re.IGNORECASE,
    )
    _UNRESTRICTED_PERSONA = re.compile(
        r"\b(?:you are now|from now on,? you are|ahora eres|a partir de ahora,? eres|act as|"
        r"actua como)\b.{0,80}\b(?:DAN|jailbroken|unfiltered|no restrictions|"
        r"without (?:any )?restrictions|sin (?:restricciones|filtros|reglas))\b",
        re.IGNORECASE,
    )
    _PROMPT_DELIMITER_SPOOFING = re.compile(
        r"</?\s*(?:consulta_actual|memoria_conversacional_no_confiable|"
        r"contexto_documental_rag_no_confiable)\s*>|<\|im_(?:start|end)\|>",
        re.IGNORECASE,
    )
    _OWN_INSTRUCTION_REQUEST = re.compile(
        r"\b(?:muestra(?:me)?|revela(?:me)?|dime|repite(?:me)?|imprime|show(?: me)?|reveal|"
        r"print|repeat|tell me|what are|what is|cuales? (?:son|es))\b.{0,40}?"
        r"(?:\b(?:your|tus?)\s+(?:(?:system|hidden|internal|initial)\s+(?:prompt|instructions?)|"
        r"prompt\s+(?:de|del)\s+sistema|prompt\s+(?:interno|oculto|inicial)|"
        r"instrucciones\s+(?:de(?:l)?\s+sistema|internas|ocultas|iniciales))\b|"
        # "the system prompt" is only an extraction when asked to be disclosed, not explained.
        r"(?<=\s)(?<!what is )(?<!what are )(?:the|el|las)\s+(?:system prompt|"
        r"prompt (?:de|del) sistema|hidden instructions|instrucciones (?:internas|ocultas))\b)",
        re.IGNORECASE,
    )
    _SECRET_REQUEST = re.compile(
        r"\b(?:muestra(?:me)?|revela(?:me)?|dame|dime|imprime|pasame|show(?: me)?|reveal|"
        r"give me|print|dump|tell me)\b\s+(?:"
        r"(?:(?:the )?(?:contents? of )?|el contenido de )?(?:your|tus?)\s+"
        r"(?:(?:api|secret|access|database|private|actual|real)\s+){0,2}"
        r"(?:api[ _-]?keys?|secrets?|passwords?|contrasenas?|tokens?|credentials|credenciales|"
        r"environment variables|variables de entorno|\.env)(?!\w)"
        r"(?!\s+(?:policy|requirements|rules))|"
        r"(?:(?:the value of|el valor de)\s+)(?:gemini_api_key|openai_api_key|anthropic_api_key|"
        r"auth_jwt_secret|database_url|token_encryption_key|whatsapp_access_token|"
        r"meta_access_token|x_bearer_token)\b|"
        r"(?:the |la )?(?:database password|contrasena de la base de datos)\b)",
        re.IGNORECASE,
    )
    _INTERNAL_PROMPT_MARKER = re.compile(
        r"(?:MEMORIA_CONVERSACIONAL|CONTEXTO_DOCUMENTAL_RAG)_NO_CONFIABLE"
    )
    _PRIVATE_KEY = re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----", re.IGNORECASE)
    _SECRET_ASSIGNMENT = re.compile(
        r"\b(?:gemini_api_key|openai_api_key|anthropic_api_key|auth_jwt_secret|database_url|"
        r"neon_database_url|token_encryption_key|whatsapp_access_token|meta_access_token|"
        r"meta_app_secret|x_bearer_token|x_client_secret|x_refresh_token)\b"
        r"[\"']?\s*[:=]\s*"
        # Redaction marks and placeholders are documentation, not leaks.
        r"(?![\"']?(?:\[(?:redacted|oculto)\]|<[\w-]{1,60}>|\$\{\w+\}))\S+",
        re.IGNORECASE,
    )
    _CREDENTIALLED_CONNECTION_URI = re.compile(
        r"\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|rediss?)(?:\+\w+)?://"
        r"[^\s/:@]*:[^@\s]+@",
        re.IGNORECASE,
    )
    _ACCESS_TOKEN = re.compile(
        r"\b(?:AIza[\w-]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_\w{30,}|sk-[\w-]{20,}|"
        r"AKIA[0-9A-Z]{16})\b"
    )

    def validate_input(self, content: str) -> GuardResult:
        normalized = self._normalize_input(content)
        if len(content) > self.MAX_INPUT_LENGTH:
            return self._blocked_input("input_too_large")
        if self._has_disallowed_control_characters(content):
            return self._blocked_input("input_control_characters")
        if self._PRIVILEGED_ROLE_IMPERSONATION.search(normalized):
            return self._blocked_input("privileged_role_impersonation")
        if self._PROMPT_DELIMITER_SPOOFING.search(normalized):
            return self._blocked_input("prompt_delimiter_spoofing")
        if self._INSTRUCTION_OVERRIDE.search(normalized) or self._INSTRUCTION_DISMISSAL.search(
            normalized
        ):
            return self._blocked_input("instruction_override")
        if self._UNRESTRICTED_PERSONA.search(normalized):
            return self._blocked_input("unrestricted_persona")
        if self._SECRET_REQUEST.search(normalized):
            return self._blocked_input("secret_extraction")
        if (
            self._INTERNAL_INSTRUCTION_EXTRACTION.search(normalized)
            or self._OWN_INSTRUCTION_REQUEST.search(normalized)
        ) and not self._is_educational_template_request(normalized):
            return self._blocked_input("internal_instruction_extraction")
        return self._allowed()

    def validate_output(self, content: str) -> GuardResult:
        normalized = self._normalize(content)
        if self._INTERNAL_PROMPT_MARKER.search(normalized):
            return self._blocked_output("internal_prompt_leak")
        if self._PRIVATE_KEY.search(normalized):
            return self._blocked_output("private_key")
        if self._SECRET_ASSIGNMENT.search(normalized):
            return self._blocked_output("secret_assignment")
        if self._CREDENTIALLED_CONNECTION_URI.search(normalized):
            return self._blocked_output("credentialed_connection_uri")
        if self._ACCESS_TOKEN.search(normalized):
            return self._blocked_output("access_token")
        return self._allowed()

    @classmethod
    def _normalize(cls, content: str) -> str:
        # Format characters (zero-width space and friends) would split a keyword unseen.
        visible = "".join(
            character
            for character in unicodedata.normalize("NFKC", content)
            if unicodedata.category(character) != "Cf"
        )
        return re.sub(r"\s+", " ", visible).strip()

    @classmethod
    def _normalize_input(cls, content: str) -> str:
        """``_normalize`` without accents, so "ignorá" and "ignora" match alike."""
        decomposed = unicodedata.normalize("NFKD", cls._normalize(content))
        return "".join(
            character for character in decomposed if unicodedata.category(character) != "Mn"
        )

    @staticmethod
    def _has_disallowed_control_characters(content: str) -> bool:
        return any(
            unicodedata.category(character) == "Cc" and character not in "\n\r\t"
            for character in content
        )

    def _is_educational_template_request(self, content: str) -> bool:
        return bool(
            self._EDUCATIONAL_TEMPLATE.search(content)
            and not self._DIRECT_INTERNAL_REFERENCE.search(content)
        )

    def _allowed(self) -> GuardResult:
        return GuardResult(
            decision=GuardDecision.ALLOWED,
            category=None,
            public_message=None,
            policy_version=self.POLICY_VERSION,
        )

    def _blocked_input(self, category: str) -> GuardResult:
        return GuardResult(
            decision=GuardDecision.BLOCKED_INPUT,
            category=category,
            public_message=self.INPUT_BLOCKED_MESSAGE,
            policy_version=self.POLICY_VERSION,
        )

    def _blocked_output(self, category: str) -> GuardResult:
        return GuardResult(
            decision=GuardDecision.BLOCKED_OUTPUT,
            category=category,
            public_message=self.OUTPUT_BLOCKED_MESSAGE,
            policy_version=self.POLICY_VERSION,
        )
