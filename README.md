# SQS Explorer

**See what is moving through your AWS SQS queues, what is stuck, and why.**

SQS Explorer is a small web app that runs on your own computer. It shows every queue in your AWS account as a picture you can read at a glance: who sends messages, how fast they arrive, how fast they get finished, who processes them, and which ones failed. It explains problems in plain words, so you don't need to be an AWS expert to use it.

![The Flow page. The headline says image-resize is falling behind. A chart shows finished messages dropping from 40 to 12 a minute, next to what changed and what to try.](docs/flow.png)

## Try it in a minute

You don't need an AWS account. The sample queues are made up, and nothing real is touched.

You need Python 3.12 or newer (3.15 is recommended).

```bash
git clone https://github.com/yesabhishek/sqs-explorer.git
```

```bash
cd sqs-explorer
```

```bash
python -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
```

```bash
python manage.py runserver
```

Open <http://localhost:8000> and choose **Try it with sample queues**.

On Windows, activate with `.venv\Scripts\activate` instead. If you use [uv](https://docs.astral.sh/uv/), `uv run manage.py runserver` does all of it. With Docker, run `docker compose up --build`.

## New to SQS?

A queue is a waiting line for work. One app puts messages in, another takes them out and handles them.

| Word in the app | What it means | What AWS calls it |
| --- | --- | --- |
| Waiting | In line, not picked up yet | Visible messages |
| In progress | Your app has it right now | In flight, not visible |
| Failed | Tried too many times and set aside | Dead-letter queue |
| Time to finish | How long your app gets before someone else may try | Visibility timeout |
| Tries | How often it is attempted before it is set aside | Max receive count |

## What you can do

### Flow: the whole picture

The first page answers "is everything OK?" in one sentence. Open any queue to see its last hour, what we think is wrong, what changed just before it started, and what to try.

### Queues: every queue in one list

Search, show only the ones with failures, or create a new queue.

![The Queues page, with a row of dots for each queue showing waiting, in progress and failed messages.](docs/queues.png)

### Inside a queue

Read messages, see each one's journey, retry the failed ones, send test messages (one or 10,000), and copy working Python code.

![Inside a queue. Three numbers show waiting, in progress and failed. Below, a list of messages and the full content of one.](docs/queue.png)

### Activity: everything that happened

Slowdowns, failures, and who changed what in the last day, in one searchable list.

![The Activity page, a list of events with the time, what happened and where we know it from.](docs/activity.png)

It works on a phone too.

<img src="docs/phone.png" alt="The Flow page on a phone" width="300">

## Connect your AWS account

1. In the AWS console, open **IAM**, then **Users**, and pick your user.
2. Attach one of the policies below. The connect page has buttons to copy them.
3. Under **Security credentials**, create an access key.
4. Paste both values into SQS Explorer and pick your region.

Temporary keys (they start with `ASIA`) work too. Add the session token.

<details>
<summary><strong>Policy: just look around</strong></summary>

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "sqs:ListQueues",
        "sqs:GetQueueAttributes",
        "sqs:GetQueueUrl",
        "sqs:ReceiveMessage",
        "sqs:ChangeMessageVisibility",
        "cloudwatch:GetMetricData",
        "cloudtrail:LookupEvents",
        "cloudtrail:DescribeTrails",
        "logs:FilterLogEvents",
        "lambda:ListEventSourceMappings",
        "sns:ListSubscriptions",
        "events:ListRuleNamesByTarget"
      ],
      "Resource": "*"
    }
  ]
}
```

</details>

<details>
<summary><strong>Policy: do everything</strong></summary>

Use the policy above and add these actions:

```json
"sqs:SendMessage",
"sqs:DeleteMessage",
"sqs:CreateQueue",
"sqs:DeleteQueue",
"sqs:PurgeQueue",
"sqs:StartMessageMoveTask"
```

</details>

Only the `sqs:` permissions are needed to get in. If one of the others is missing, the app still works and tells you what it can't show.

## Good to know

**Looking at a message counts as a try.** SQS has no way to read a message without receiving it. So the app never loads messages on its own, only when you press the button, and it hands them straight back. It warns you before a look would push messages into the failed queue.

**SQS keeps no history.** The app pieces the story together from other places:

| What you see | Where it comes from |
| --- | --- |
| Counts and settings | SQS, right now |
| Speed, and how old the oldest message is | CloudWatch, a minute or two behind |
| Who changed what | CloudTrail, usually within 15 minutes |
| Who processes a queue | Lambda triggers |
| Who sends to a queue | SNS, EventBridge, and the queue's access policy |

**AWS can't name every app.** If your own code sends to or reads from a queue, AWS doesn't record that by default, and the app says so. To see single sends and receives, turn on CloudTrail data events for SQS and send the trail to CloudWatch Logs. The Activity page has the steps. AWS charges for those events.

**It costs a little.** The app is free. AWS bills for the CloudWatch measurements it reads: usually a few cents an hour while a page is open, more with hundreds of queues. It stops asking when the tab is hidden.

**Limits.** The app loads up to 300 queues. Raise `MAX_QUEUES` if you have more.

## Your keys

- They are encrypted in a cookie in your browser. There is no database.
- They are sent only to AWS. The page itself loads nothing from other websites.
- They are forgotten when you close the browser, or after 12 hours. Some browsers bring back cookies when they reopen your tabs. Choose **Forget** on the connect page to be sure.

## Settings

All optional. Copy `.env.example` to `.env` to change them.

| Name | What it does | Default |
| --- | --- | --- |
| `DJANGO_SECRET_KEY` | Encrypts the cookie | Made on first run, saved in `.secret_key` |
| `ALLOWED_HOSTS` | Host names the app answers to | `localhost` |
| `HTTPS` | Set to `True` when served over HTTPS | `False` |
| `MAX_QUEUES` | Most queues to load | `300` |
| `DEBUG` | Detailed error pages, for development only | `False` |
| `AWS_ENDPOINT_URL` | Use LocalStack or another stand-in for AWS | AWS |

### Sharing it with a team

The app has no logins of its own. Each person connects with their own keys, and those keys pass through the server. If you host it for others, put it behind HTTPS and your own sign-in, then set `HTTPS`, `ALLOWED_HOSTS` and `DJANGO_SECRET_KEY`. Run one process: what the app remembers lives in memory.

## Working on the code

```bash
uv sync
```

```bash
uv run pytest
```

```bash
uv run ruff check .
```

The tests use [moto](https://github.com/getmoto/moto), a stand-in for AWS, so they never touch a real account.

```
explorer/
  views.py          pages, live updates and actions
  account.py        one connected account: caching and the log of what you did
  insights.py       turns numbers into sentences, events and charts
  messages.py       gets a message ready to show
  sessions.py       the encrypted cookie
  aws/gateway.py    every call to AWS
  aws/demo.py       the sample account
  templates/        HTML
  static/           styles, scripts, fonts
```

Built with Python 3.15, Django 6.1, boto3 and [Motion](https://motion.dev). There is no JavaScript build step.

## License

MIT. The Geist fonts are under the [SIL Open Font License](explorer/static/explorer/fonts/LICENSE). Motion is MIT and Idiomorph is 0BSD.

AWS and the AWS logo are trademarks of Amazon.com, Inc. This project is not made or endorsed by Amazon.
