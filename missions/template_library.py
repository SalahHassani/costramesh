"""Templates that come with CostraMesh. People copy them to make their own."""

from typing import Any


def blank(name, label, default="", required=True):
    return {"name": name, "label": label, "default": default, "required": required}


def role(name, title, instructions, *permissions):
    return {
        "name": name,
        "title": title,
        "instructions": instructions,
        "permissions": list(permissions),
    }


def step(key, title, who, instructions, criteria, *after, **more):
    return {
        "key": key,
        "title": title,
        "role": who,
        "instructions": instructions,
        "criteria": criteria,
        "depends_on": list(after),
        **more,
    }


LIBRARY: dict[str, dict[str, Any]] = {
    "code-change": {
        "title": "Change a program",
        "description": "One agent plans the change, one writes it with tests, and an "
        "independent agent reviews the exact code. A person approves it.",
        "objective": "{{change}}",
        "constraints": "Keep the change small. Do not alter behavior that nobody asked "
        "about.\n{{limits}}",
        "blanks": [
            blank("change", "What should change, and why"),
            blank("limits", "What must stay as it is", required=False),
        ],
        "roles": [
            role(
                "planner",
                "Planner",
                "Read before you plan. Name files and risks. Do not write the code.",
            ),
            role(
                "builder",
                "Builder",
                "Follow the plan. Say so when it is wrong. Test what you change.",
            ),
        ],
        "tasks": [
            step(
                "plan",
                "Plan the change",
                "planner",
                "Plan this change: {{change}}\nName the files that change, the steps, "
                "the tests that prove it, and what could break.",
                "Another agent can write the change from this plan without a question.",
                contract={"output": "A numbered plan with files, tests and risks"},
            ),
            step(
                "build",
                "Write the change and its tests",
                "builder",
                "Make this change: {{change}}\nFollow the plan from the earlier task. "
                "Add tests that fail without the change.",
                "The change works as asked, new tests cover it, and all tests pass.",
                "plan",
                reviews=1,
                code=True,
                contract={"output": "Changed code with tests", "tests": True},
            ),
        ],
    },
    "bug-fix": {
        "title": "Fix a bug",
        "description": "Find the cause first, then fix it with a test that shows the bug. "
        "An independent agent reviews the exact code.",
        "objective": "Fix this bug: {{bug}}",
        "constraints": "Fix the cause and not only the sign of it. Keep the change small.",
        "blanks": [
            blank("bug", "What goes wrong"),
            blank("steps", "How to see it", "Not known", required=False),
            blank("expected", "What should happen instead"),
        ],
        "roles": [
            role(
                "engineer",
                "Engineer",
                "Prove the cause before you change anything. Say what you did not check.",
            )
        ],
        "tasks": [
            step(
                "cause",
                "Find the cause",
                "engineer",
                "The bug: {{bug}}\nHow to see it: {{steps}}\nExpected: {{expected}}\n"
                "Find the cause. Name the file and the line, and explain how the cause "
                "leads to what people see.",
                "The cause explains everything that was reported.",
                contract={"output": "The cause, with file and line"},
            ),
            step(
                "fix",
                "Fix it with a test",
                "engineer",
                "Fix the cause that the earlier task found.\nThe bug: {{bug}}\n"
                "Expected: {{expected}}\nAdd a test that fails without the fix.",
                "The new test fails on the old code and passes now. All tests pass.",
                "cause",
                reviews=1,
                code=True,
                contract={"output": "The fix with a test", "tests": True},
            ),
        ],
    },
    "research-brief": {
        "title": "Answer a question with sources",
        "description": "Two agents look for evidence separately. One writes a brief that "
        "cites it, and an independent agent reviews the brief.",
        "objective": "Answer this question for {{reader}}: {{question}}",
        "constraints": "Separate facts from opinions. Say what is not known. {{limits}}",
        "blanks": [
            blank("question", "The question"),
            blank("reader", "Who will read the answer", "a busy reader"),
            blank("limits", "Limits, such as a period or a region", required=False),
        ],
        "roles": [
            role(
                "supporter",
                "Researcher",
                "Publish each fact as a finding with its source and how sure it is.",
                "knowledge.read",
                "knowledge.publish",
            ),
            role(
                "skeptic",
                "Second researcher",
                "Look for what speaks against the obvious answer. Publish each fact as a "
                "finding with its source.",
                "knowledge.read",
                "knowledge.publish",
            ),
            role(
                "writer",
                "Writer",
                "Use only findings that you can cite. Write short sentences.",
                "knowledge.read",
            ),
        ],
        "tasks": [
            step(
                "evidence",
                "Collect evidence",
                "supporter",
                "Collect evidence that answers: {{question}}\n{{limits}}",
                "At least three findings, each with a source that a person can check.",
            ),
            step(
                "doubts",
                "Look for what speaks against it",
                "skeptic",
                "Question: {{question}}\n{{limits}}\nFind evidence against the usual "
                "answer, gaps, and sources that disagree.",
                "Each doubt has a source, or says that no source was found.",
            ),
            step(
                "brief",
                "Write the brief",
                "writer",
                "Write a brief for {{reader}} that answers: {{question}}\nStart with the "
                "answer. Then give the evidence, what speaks against it, and what is not "
                "known. Cite the shared findings.",
                "The answer comes first, and every important claim cites a finding.",
                "evidence",
                "doubts",
                reviews=1,
                contract={"output": "A brief of at most one page", "evidence": 2},
            ),
        ],
    },
    "document": {
        "title": "Write a document",
        "description": "Outline, draft, and a check by an independent agent. The result "
        "is a file, so it needs an agent such as Claude Code or Codex.",
        "objective": "Write this document for {{reader}}: {{topic}}",
        "constraints": "Language: {{language}}. Do not invent facts, names or numbers.",
        "blanks": [
            blank("topic", "What the document is about, and what it must achieve"),
            blank("reader", "Who will read it"),
            blank("language", "Language", "English"),
            blank("facts", "Facts that must be right", required=False),
        ],
        "roles": [
            role(
                "writer",
                "Writer",
                "Write plainly. Mark every fact that you could not check.",
            )
        ],
        "tasks": [
            step(
                "outline",
                "Outline the document",
                "writer",
                "Outline a document for {{reader}} about: {{topic}}\nFacts: {{facts}}\n"
                "List the questions that only a person can answer.",
                "Every part has a purpose for the reader. Open questions are listed.",
            ),
            step(
                "draft",
                "Write the document",
                "writer",
                "Write the document from the outline, in {{language}}.\nTopic: {{topic}}\n"
                "Reader: {{reader}}\nFacts: {{facts}}\nReturn it as one Markdown file.",
                "The document follows the outline and uses only given or cited facts.",
                "outline",
                reviews=1,
                contract={
                    "output": "One Markdown file",
                    "files": ["*.md"],
                },
            ),
        ],
    },
}
