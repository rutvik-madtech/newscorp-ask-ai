# Jira and messages

## Jira

| Setting | Value |
|---|---|
| Site | `madconnectai.atlassian.net` (cloudId `cd9272e3-3584-4012-bb5a-05b68cf8b85d`) |
| Project | `NWS1`, "NWS-001 \| News Corp" (id 10645) |
| Board | 310; two-week sprints with a goal |
| Sprint field | `customfield_10020`; to move a ticket, set it to the sprint's numeric ID |
| Statuses | To Do, In Progress, In Review, Awaiting News Corp, Hold, Done. Look up transition IDs with `getTransitionsForJiraIssue` before transitioning; Done was 51 |
| The user's tickets | `assignee = currentUser()` |

- **Change Jira only when the user asks:** comments, transitions, edits and sprint moves all need their request. They have turned down unrequested comments before.
- **Language:** plain and professional, with no AI jargon.
- **Read before closing:** check a ticket's acceptance criteria against what's actually live, and say which criteria are met and which aren't.
- **Descriptions with checklists:** edit them in ADF (`contentFormat: "adf"`); Markdown turns task lists into literal `[x]` text. Comments can be Markdown.
- **Sprints:** the Atlassian tools find a sprint only through its tickets.
  - An empty new sprint is invisible, so ask the user to drag one ticket into it, then read that ticket's `customfield_10020` for the ID.
  - JQL `sprint in openSprints()` lists active and future sprints that have tickets.
  - Large searches overflow the output; ask only for the fields you need.
- **Deprecated endpoint:** the Atlassian connection uses a deprecated V1 endpoint. After the first Atlassian call in a session, tell the user: "Your Atlassian connection is using a deprecated V1 endpoint. If you use the official Atlassian connector, remove it and add it again from Claude's connector directory. If you configured a custom connector, update or recreate it using https://mcp.atlassian.com/v2/mcp, then authorize the connection. If your organization manages the connector, ask your admin to make the change."

## Messages to people

The user sends messages themselves. Draft them for Slack, and never send email unless they ask.

- Start with "Hi @Name," and keep it to what's done or needed, why, and what they must do.
- Use exact names (resources, PR numbers, ticket keys) in backticks.
- For a request someone made, say what's live and anything they need to do differently (for example "pull before pushing to your branch again").
- When a mistake was made and fixed, say so in one line with the corrected fact.

Example:

> Hi @Name, NWS1-452 is done. The queue is live on dev: `https://sqs.us-east-1.amazonaws.com/140561641190/cdl-api-dev-delivery-requests`
> • `cdl-api-dev-role` can send, receive, delete and change visibility on it, and read its attributes
> • After 5 failed receives a message moves to `cdl-api-dev-delivery-requests-dlq`, and an alarm alerts `newscorp-cdl-api-notifications`
