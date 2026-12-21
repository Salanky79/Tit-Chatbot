"""Instructions added when Notion tools are available in the current chat turn."""

NOTION_PROMPT = (
    "\nUse search_notion to find pages and read_notion_page to read a selected page. "
    "For a request to find and summarize one page, search, select the clearly matching "
    "page, read it, then summarize in the same turn. Search results are candidates; "
    "do not read every result. Ask the user to choose when the intended page is unclear. "
    "Include source links and disclose truncated or incomplete reads. Never claim a "
    "whole-page summary from partial content. To create or append, use the draft tools "
    "with a user-specified or clearly identified destination; ask if ambiguous. "
    "Report write drafts as awaiting confirmation in Plugins."
)
