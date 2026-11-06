This Privacy Policy explains what information dari.dev collects, how we use it, and the choices you have. "Dari," "we," and "us" refer to Mupt, Inc., which operates dari.dev, the Dari app at app.dari.dev, the Dari Routing API, and the related docs and command-line tools.

**Summary.** We keep stored request and response payloads indefinitely, unless you ask us to delete them. Routers configured for zero data retention store no request or response payloads. We do not sell your personal information.

# Information We Collect

**Account information.** When you sign in, we receive your email address and, if you use Google sign-in, the name and profile details Google shares with us. Sign-in and session management are handled by Supabase. We also store the organizations you create or join, your role in each, and the invitations you send.

**Provider credentials.** If you connect model provider API keys or subscription accounts, we store those credentials encrypted. We use them only to make requests you direct through Dari.

**Requests and responses.** When you send requests through the Dari Routing API or a Dari router, we process the request content, including prompts, messages, tool calls, and model responses, and forward it to the model provider Dari selects for that request. We always record request metadata such as the selected model and provider, token counts, cost, latency, and routing decisions.

**Stored payloads.** For routers that do not use zero data retention, we store the normalized request and response payloads so you can review conversations in the Dari app. Routers configured for zero data retention store no request or response payloads. We keep stored payloads indefinitely. They are not deleted automatically; we delete them only when you ask us to, as described under Your Choices and Rights.

**Billing information.** Payments are processed by Stripe. We receive billing details such as your name, billing email, and the status and amount of your subscriptions, credits, and invoices. We do not store full payment card numbers.

**Usage and analytics.** In the Dari app, we use PostHog to record page views, interactions, and session replays. We identify signed-in users to PostHog by email address and display name, along with their organization. Form inputs are masked in session replays, but text shown on screen, which can include conversation content, may be captured. The routing service also sends PostHog an event for each routed request, with identifiers, the selected models and providers, and request status. Our public websites do not use PostHog.

**Error and diagnostic data.** We use Sentry to receive error reports and performance data from our services. We configure Sentry not to send personal data by default, but error reports can include technical details such as stack traces, request paths, and identifiers.

**Communications.** We send transactional emails, such as sign-in and invitation emails, through Resend.

**Cookies and local storage.** The Dari app uses cookies and browser local storage to keep you signed in and to support analytics.

# How We Use Information

We use information to:

- provide, operate, and secure Dari, including routing your requests and showing your conversation history;
- process payments, track credits and usage, and send invoices;
- send service emails, security notices, and responses to your support requests;
- detect abuse, fraud, and outages, and debug errors;
- understand how the app is used so we can improve it; and
- comply with legal obligations and enforce our terms.

We do not sell your personal information.

# How We Share Information

We share information only with the following service providers and in the situations described below.

- **Model providers.** We send request content to the model provider selected for each request, such as Anthropic, OpenAI, Google, or an open-weight model host. Each provider processes that content under its own terms and privacy policy, which govern whether it is retained and whether it may be used for training. On zero data retention routers, Dari is designed to send requests only to zero-data-retention upstreams.
- **Routing and title models.** Dari's routing model, which chooses the model for each request, is hosted by Modal and receives conversation context. We also send conversation content to a model that writes conversation titles, except for requests on zero data retention routers.
- **Infrastructure and data processors.** Google Cloud hosts our services and stores payloads. Supabase handles authentication. Stripe handles payments. PostHog and Sentry handle analytics and error reporting. Resend delivers email.
- **Legal and safety.** We may disclose information if required by law, to protect the rights and safety of people, or to investigate misuse.
- **Business transfers.** If we are involved in a merger, acquisition, or sale of assets, information may transfer as part of that transaction, subject to this policy.

# Retention

We keep account and billing records for as long as your account is active and for a reasonable period afterward to meet legal and accounting obligations. We keep stored request and response payloads indefinitely, unless you ask us to delete them or we are required to delete them by law.

# Security

We encrypt provider credentials at rest, restrict access to production systems to authorized personnel, and use encrypted connections between your browser, our services, and our providers. No system is perfectly secure, so we cannot guarantee absolute security.

# Your Choices and Rights

You can view and update your account details in the Dari app. You can choose zero data retention for a router so that no request or response payloads are stored. Depending on where you live, you may have the right to access, correct, export, or delete your personal information, and to object to or restrict certain processing. To make a request, contact us at avyay@mupt.ai. We will respond within the time required by applicable law.

# Legal Bases for Processing (EEA and UK)

If you are in the European Economic Area or the United Kingdom, we process personal information on these bases: to perform our contract with you, including providing the Service, routing requests, and billing; for our legitimate interests in securing, monitoring, and improving the Service, where those interests are not overridden by your rights; to comply with legal obligations; and, for analytics and session replay, our legitimate interest in understanding how the Service is used. You also have the right to lodge a complaint with your local data protection authority.

# California Privacy Rights

This section applies to California residents under the California Consumer Privacy Act, as amended by the California Privacy Rights Act.

In the past twelve months we have collected these categories of personal information: identifiers, such as your name, email address, and account IDs; commercial information, such as billing and subscription records; internet or other network activity, such as usage and session data; and user content, such as prompts, model responses, and stored payloads. We collect this information from you, from your use of the Service, and from the service providers described above. We use it for the purposes described in this policy and disclose it to the service providers described in How We Share Information. We retain each category as described in Retention.

We use sensitive personal information, such as account credentials and provider keys, only to provide the Service.

We do not sell personal information, and we do not share it for cross-context behavioral advertising. You have the right to know what personal information we collect, use, and disclose; to request deletion or correction of your personal information; to opt out of sale or sharing; to limit our use of sensitive personal information where applicable; and not to be discriminated against for exercising these rights. To exercise them, contact us at avyay@mupt.ai. We may need to verify your identity before we act on a request.

# Children

Dari is not directed to anyone under 18, and we do not knowingly collect personal information from anyone under 18. If you believe a child has provided us information, contact us and we will delete it.

# International Transfers

Our service providers and model providers may be located in the United States and other countries, so personal information may be transferred outside the European Economic Area, the United Kingdom, or Switzerland. For transfers from those regions, we rely on the Standard Contractual Clauses approved by the European Commission and, where applicable, the UK International Data Transfer Addendum, or another lawful transfer mechanism.

# Changes to This Policy

We may update this policy from time to time. If the changes are material, we will notify you in the app or by email before they take effect. The "Last updated" date at the top of this page shows when the policy was last revised.

# Contact

Questions about this policy can be sent to avyay@mupt.ai.
