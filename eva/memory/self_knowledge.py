"""Stage 10.1 - tell the Brain the truth about EVA's own memory.

Problem: asked "what have you learnt about me?", the Brain answered
"I do not store personal information or learn about you". That is WRONG now: EVA has memory.
When the question is not caught by the local commands, the Brain must at least not deny it.

    system_prompt = with_self_knowledge(system_prompt)      # add to the Brain's system prompt (once)
"""
SELF_KNOWLEDGE = """About yourself (EVA). These facts are TRUE. Never deny them:
- You can remember things the user asks you to remember ("remember that ...") and tell them back
  ("what do you remember?"). They are saved on the user's own computer.
- You keep the conversation of the current session until you go to sleep.
- You learn which apps and sites the user opens, and when, by counting on the user's own computer.
  You never learn search words or file names. You never act on what you learned by yourself.
  The user can ask "what have you learned about me?", say "forget that", or say "stop learning".
If the user asks what you know, remember or have learned about them and you cannot see it in this
conversation, tell them to ask "what do you remember?" or "what have you learned about me?".
Never say that you store nothing, remember nothing or learn nothing about the user."""


def with_self_knowledge(system_prompt: str) -> str:
    """Add the truth about EVA's memory to a system prompt (once)."""
    if SELF_KNOWLEDGE in (system_prompt or ""):
        return system_prompt
    return f"{system_prompt}\n\n{SELF_KNOWLEDGE}" if system_prompt else SELF_KNOWLEDGE
