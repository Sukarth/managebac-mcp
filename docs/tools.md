# Tool reference

By default every tool is read-only on ManageBac. `download_file` writes a file to your computer, and `managebac_setup` stores credentials in your OS keychain; neither changes anything on ManageBac. Optional [write tools](#write-tools-opt-in) exist but are off unless you turn them on.

Ids (class, task, file, folder…) come from earlier results, so the assistant usually starts with `list_classes` or `list_tasks`.

## Account

| Tool | What it returns | Source |
|---|---|---|
| `managebac_status` | Whether sign-in works, school name, role, timezone, which credential source is used | login + page config |
| `managebac_setup` | Opens a one-time local sign-in page and saves the login to the keychain | local page |
| `get_profile` | Name, contact/exam fields shown on the profile, portfolio counts, IB core project links | profile page |

## Classes

| Tool | Arguments | What it returns |
|---|---|---|
| `list_classes` | none | Every enrolled class: id, name, programme (`ib`, `myp`, …), HL/SL levels, unit/task counts |
| `get_class` | `class_id` | Subject, levels, tabs, teachers with email, latest activity |
| `get_class_activity` | `class_id`, `page` | Activity feed (files, tasks, units added), newest first |
| `get_class_members` | `class_id` | Teachers and the student roster |
| `list_units` | `class_id` | Units with start week, duration, current/completed, lesson and task counts |
| `get_unit` | `class_id`, `unit_id` | Published unit plan sections |
| `list_discussions` / `get_discussion` | `class_id` (or group id with `group=true`), `discussion_id` | Threads and posts |

## Tasks, grades and calendar

| Tool | Arguments | What it returns |
|---|---|---|
| `list_tasks` | `view` = `upcoming` · `past` · `overdue`, `class_id`, `limit` | Tasks and deadlines with exact due time (ISO with offset), class, labels, status, grade if published |
| `get_class_tasks` | `class_id`, `term_id` | All tasks in a class, completion stats, category weights, available terms |
| `get_task` | `task_id`, `class_id` (omit for programme deadlines such as EE/TOK) | Description, teacher, status, grade/points/comments, attachments, your dropbox submissions with similarity index |
| `get_grades` | `class_id`, `term_id` | Assessed tasks, category weights and averages where published |
| `get_calendar` | `start`, `end` (YYYY-MM-DD), `class_id` | Calendar items with type (`CoreTask`, `Deadline`, `Event`…), category and description |
| `get_timetable` | `week_start` | Lessons by day and period, if your school publishes timetables |

## Notifications

| Tool | Arguments | What it returns |
|---|---|---|
| `list_notifications` | `kind` = `all` · `unread` · `read` · `starred`, `page`, `per_page`, `include_body` | Notifications with sender, origin class, preview and unread count |
| `get_notification` | `notification_id` | Full text of one notification |

## Files

| Tool | Arguments | What it returns |
|---|---|---|
| `list_files` | `class_id`, `folder_id`, `page` | Folders and files with size, date and uploader |
| `read_file` | `class_id`, `file_id`, `folder_id`, `offset`, `max_chars` | The file's text. PDF, DOCX, PPTX, XLSX, HTML and plain-text/code files. Long files are paged with `offset` / `next_offset` |
| `download_file` | `class_id`, `file_id`, `folder_id`, `directory` | Saves the file locally (default `~/Downloads/ManageBac` or `MANAGEBAC_DOWNLOAD_DIR`) and returns the path. A custom `directory` must be inside Downloads, Documents, Desktop or `MANAGEBAC_DOWNLOAD_DIR` |

## IB programme

| Tool | Arguments | What it returns |
|---|---|---|
| `get_cas` | none | Overall CAS progress and every experience: status, strands, dates, hours, reflection count |
| `get_cas_experience` | `experience_id` | Description and goals, learning outcomes, approval, hours |
| `get_ib_core` | none | Extended Essay, TOK Exhibition and TOK Essay: status, prompt / research question fields, uploaded documents |

## Search and fallback

| Tool | Arguments | What it returns |
|---|---|---|
| `search` | `query`, `scope` = `all` · `classes` · `groups` · `files` · `guides` | ManageBac's global search results |
| `list_groups` | none | Your groups and other visible groups |
| `read_page` | `path`, `max_chars` | Plain text and links of any `/student/...` page, for anything the other tools don't cover |

## Write tools (opt-in)

These tools only exist when the server is started with `--allow-writes` or `MANAGEBAC_ALLOW_WRITES=1` (see [configuration](configuration.md#write-tools)).

Every write works in two steps:

1. Call the tool without `confirmation_code`. Nothing is changed. You get a preview of exactly what will happen and a one-time `confirmation_code` (valid for 10 minutes).
2. After the user approves, call the same tool again with **identical arguments** plus the code. The change is sent once and never retried automatically.

The code is returned to the assistant, so it is not proof that you approved: keep your client's per-tool approval on for write tools. If the client supports MCP form elicitation, you are also asked to approve the change directly in the client before it is sent. Upload previews show the full local path of every file that will be read. Write tools carry `destructive_hint` / `idempotent_hint` annotations so clients can ask for permission as well.

| Tool | Arguments | What it does | Who can see it |
|---|---|---|---|
| `update_notification` | `notification_id`, `action` = `read` · `unread` · `star` · `unstar` | Changes one notification's read or starred state | only you |
| `mark_all_notifications_read` | none | Marks every notification as read | only you |
| `create_calendar_event` | `name`, `date`, `time`, `duration_minutes`, `all_day`, `location`, `notes` | Adds a private event to your personal calendar | only you |
| `update_calendar_event` | `event_id` and any of the fields above | Changes only the fields you pass | only you |
| `delete_calendar_event` | `event_id` | Deletes a personal event (school events can't be deleted) | only you |
| `create_cas_experience` | `name`, `strands`, `start_date`, `end_date`, `description`, `creativity_hours` / `activity_hours` / `service_hours`, `cas_project`, `approaches`, `service_type`, `learning_outcomes`, `supervisor_*` | Creates a CAS experience | CAS coordinator / advisor |
| `update_cas_experience` | `experience_id` and any of the fields above | Changes only the fields you pass; lists replace the current selection | CAS coordinator / advisor |
| `delete_cas_experience` | `experience_id` | Deletes the experience with all its reflections and comments | CAS coordinator / advisor |
| `add_cas_reflection` | `experience_id`, `kind` = `journal` · `website` · `video` · `file` · `photos`, `text`, `url`, `file_path`, `photos` (list of `{path, caption}`), `learning_outcomes` | Adds a reflection or evidence entry: journal text (links become clickable), a website link, a YouTube/Vimeo/Dailymotion video, any file up to 100 MB, or up to 20 JPEG/PNG/GIF photos with captions | CAS coordinator / advisor |
| `update_cas_reflection` | `experience_id`, `reflection_id`, `text`, `learning_outcomes` | Edits a reflection | CAS coordinator / advisor |
| `delete_cas_reflection` | `experience_id`, `reflection_id` | Deletes a reflection | CAS coordinator / advisor |
| `add_cas_comment` | `experience_id`, `text` | Posts a comment on an experience | CAS coordinator / advisor |
| `delete_cas_comment` | `experience_id`, `comment_id` | Deletes one of your comments | CAS coordinator / advisor |

Text fields accept plain text (turned into paragraphs) or HTML. Learning outcomes can be given by name, and partial names work (`"initiative"` → *Initiative & Planning*).

Not available on purpose: submitting work to task dropboxes, EE/TOK changes and approval requests, discussions, and joining or leaving classes or groups.
