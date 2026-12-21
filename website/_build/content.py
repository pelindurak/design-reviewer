"""Single source for the demo's sample reviews and replies.
Writes website/js/data.js and the sample exports (PDF + zip) for each sample."""

AGENT_ADDRESS = "agent1qvm8sr62enqrxsle92k8v95tzgad6rftxpp86seecrms90eghyh8zzt29rj"
AGENTVERSE_URL = f"https://agentverse.ai/agents/details/{AGENT_ADDRESS}/profile"

ASI_ONE_URL = "https://asi1.ai/ai/design-reviewer"

BRAND_RULES = "primary color #0F766E, background #EEF7F4, text color #10302D, Fraunces headings, Inter body text, friendly and concise tone"
# The same rules as the export service takes them.
BRAND = {"primary": "#0F766E", "background": "#EEF7F4", "text": "#10302D",
         "heading_font": "Fraunces", "body_font": "Inter"}
BRAND_LIST = ["Primary color #0F766E", "Background #EEF7F4", "Text color #10302D",
              "Fraunces headings, Inter body text", "Friendly and concise tone"]

SAMPLES = [
    {
        "id": "landing",
        "title": "Landing page",
        "subtitle": "Synergix, desktop",
        "file": "synergix-landing.png",
        "note": "goal: more demo bookings",
        "default_primary": "#1D4ED8 (strong blue)",
        "verdict": "Visitors can't tell what Synergix does or what to click: the headline is jargon and almost everything is too faint to read.",
        "fixes": [
            {
                "el": "Headline \"Leveraging next-generation synergistic paradigms…\"",
                "problem": "It's buzzwords that never say what the product does or who it's for, set in pale #9AA8CC on light blue.",
                "fix": "Name the outcome and the audience: \"Plan, track and ship every team project in one place\". Set it at 48–52px, bold, #0F172A.",
            },
            {
                "el": "The three hero buttons (Learn more, Get started, Contact sales)",
                "problem": "They're the same 11px size with pale text, so none of them stands out and the goal (demo bookings) has no clear path.",
                "fix": "Keep one primary button, \"Book a demo\": 18px semibold, white on {{primary}}, at least 48px tall. Turn \"Learn more\" into a text link (\"See how it works →\") and drop \"Contact sales\" from the hero.",
            },
            {
                "el": "Intro paragraph under the headline",
                "problem": "11px #CCC text with 1.1 line height over a 900px line is hard to read and fails contrast.",
                "fix": "Cut it to one sentence of 20 words or fewer. Use 18–20px, #334155, 1.5 line height and a 640px max width.",
            },
        ],
        "notes": {
            "Layout": "Twelve nav links compete with the hero. Keep Product, Pricing, Customers and Log in, plus a \"Book a demo\" button. The three grey \"Image\" boxes carry no meaning: swap them for 3 benefit cards with an icon, a title and one line each.",
            "Copy": "Drop \"Welcome to our platform\". Use a short eyebrow that names the audience instead, such as \"For operations teams\".",
            "Contrast and accessibility": "Most text is under 3:1 against the background. Aim for at least 4.5:1 for body text and 3:1 for large headings.",
            "Spacing": "There's 4px between the buttons but 70px above the images. Use one 8px scale (16, 24, 32, 64) so related things sit together.",
        },
        "works": "The hero is uncluttered and the order is sensible: headline, text, actions, then visuals. Fixing contrast and copy will do most of the work.",
        "chips": ["How do I fix number 2?", "Rewrite the headline", "Why is the button weak?"],
        "fix_details": {
            "1": "**Fix 1: the headline, step by step**\n\n1. Replace the text with \"Plan, track and ship every team project in one place\".\n2. Font: 52px, weight 800, line height 1.1, color #0F172A.\n3. Max width 820px so it wraps onto two lines.\n4. Put a 15px semibold eyebrow above it in {{primary}}: \"FOR OPERATIONS TEAMS\".\n5. Leave 16px between the eyebrow and the headline, and 18px below it.",
            "2": "**Fix 2: one clear main action**\n\n1. Keep one button: \"Book a demo\".\n2. Style: 18px semibold, white text on {{primary}}, padding 16px × 28px, 10px corner radius. It ends up about 54px tall, which is easy to tap.\n3. Next to it, add a text link \"See how it works →\" in the same color, 17px, no background.\n4. Remove \"Contact sales\" from the hero. Keep it in the footer or on the pricing page.\n5. Leave 32px between the intro sentence and the buttons.",
            "3": "**Fix 3: a readable intro**\n\n1. Shorten it to one sentence, for example: \"Synergix replaces scattered spreadsheets with one shared plan, so everyone sees what's due and who owns it.\"\n2. Font: 20px, line height 1.5, color #334155.\n3. Max width 640px, which keeps lines around 65 characters.\n4. Check contrast: #334155 on white is about 10:1.",
        },
        "rewrite": "**Headline options**\n\n1. **Plan, track and ship every team project in one place** (clear and broad)\n2. **Stop chasing updates. See every project's status at a glance.** (leads with the pain)\n3. **The shared project plan your whole team actually uses** (leads with adoption)\n\nOption 1 fits a \"Book a demo\" goal best: a visitor knows what it is in one read.",
        "why": "**Why the main button is weak**\n\n- **It isn't the main button.** Three buttons share the same size and weight, so the eye has nowhere to land.\n- **It's too small.** At 11px text and about 20px tall, it's below the 44px minimum tap size and reads like a label.\n- **It's too pale.** Pale text on pale fill is around 1.5:1, so it fades into the background.\n- **The label is vague.** \"Get started\" doesn't say what happens. \"Book a demo\" matches your goal and sets expectations.",
    },
    {
        "id": "signup",
        "title": "Mobile signup",
        "subtitle": "Sign-up screen, phone",
        "file": "mobile-signup.png",
        "note": "goal: more signups",
        "default_primary": "#8B5CF6 (violet)",
        "verdict": "This signup asks for too much and is nearly invisible: on a phone, many people will give up before they find the button.",
        "fixes": [
            {
                "el": "\"Submit\" button",
                "problem": "It's 60×20px with #555 text on #333, so it's too small to tap and barely visible.",
                "fix": "Make it full width and 54px tall, with bold 17px white text on {{primary}}. Rename it \"Create account\".",
            },
            {
                "el": "Six form fields (Name, Email, Phone, Company, Password, Confirm password)",
                "problem": "Every extra field on a phone costs signups, and Phone and Company aren't needed to start.",
                "fix": "Keep Email and Password only. Ask for name and company after signup. Drop \"Confirm password\" and add a show-password toggle instead.",
            },
            {
                "el": "Social sign-in icons (G, f, in) at the bottom",
                "problem": "Tiny unlabeled 20px boxes under the form, where most people never look.",
                "fix": "Put \"Continue with Google\" at the top as a full-width 52px white button with its label. Drop Facebook and LinkedIn unless your data shows people use them.",
            },
        ],
        "notes": {
            "Layout": "\"Create account\" at 15px #666 doesn't read as the page title. Make it \"Create your account\", 28px bold white, with a one-line subhead: \"Takes less than a minute.\"",
            "Copy": "The 8px legal text lists five policies plus marketing consent. Shorten it to \"By creating an account you agree to our Terms and Privacy Policy.\" at 13px, and ask for marketing consent separately.",
            "Contrast and accessibility": "Labels are #444 on #222, about 1.6:1. Use #E4E4E7 labels, a #52525B input border, 50px tall inputs and 16px input text (this also stops iPhones zooming in).",
            "Spacing": "8px between fields feels cramped. Use 18–24px between fields and 16px side margins or more.",
        },
        "works": "A dark theme suits an app, the single-column layout is right for a phone, and returning users get a \"Log in\" link.",
        "chips": ["How do I fix number 1?", "Rewrite the heading", "Do I really need only 2 fields?"],
        "fix_details": {
            "1": "**Fix 1: a button people can find and tap**\n\n1. Width: full width with 20px side margins. Height: 54px.\n2. Fill {{primary}}, 10px corner radius.\n3. Label \"Create account\", 17px bold white. White on the fill is above 4.5:1.\n4. Place it right under the password field, 24px below the hint text.\n5. Add a pressed state 10% darker, and show a spinner in the button while the account is being created.",
            "2": "**Fix 2: two fields instead of six**\n\n1. Keep **Email** (type=email, autocomplete=email) and **Password** (autocomplete=new-password).\n2. Under the password, add a 13px hint: \"At least 8 characters\".\n3. Add a show/hide toggle inside the password field instead of \"Confirm password\".\n4. Move Name and Company to a short welcome step after signup.\n5. Drop Phone unless you need it to verify accounts.",
            "3": "**Fix 3: social sign-in up front**\n\n1. Put \"Continue with Google\" first, below the subhead: full width, 52px tall, white fill, dark 16px semibold label and the Google logo.\n2. Under it, add a divider with \"or\" (1px #3F3F46 lines, 14px #71717A text).\n3. Then the email form.\n4. Remove the Facebook and LinkedIn icons unless they're used often.",
        },
        "rewrite": "**Heading options**\n\n1. **Create your account** with the subhead \"Takes less than a minute.\" (clear, sets expectations)\n2. **Start your free trial** (if there is one; says what they get)\n3. **Join in 30 seconds** (short and promises speed)\n\nOption 1 is the safest. Use option 2 only if the trial is real.",
        "why": "**Yes, start with 2 fields**\n\n- **Each field adds effort**, and on a phone the keyboard hides half the screen, so long forms feel even longer.\n- **Phone and Company aren't needed to create an account.** Ask later, when people already see value.\n- **\"Confirm password\" adds typing without adding much safety.** A show-password toggle prevents typos better.\n- If sales needs company names, collect them in a one-question welcome step after signup.",
    },
    {
        "id": "pricing",
        "title": "Pricing page",
        "subtitle": "Cloudly, desktop",
        "file": "cloudly-pricing.png",
        "note": "goal: more trial starts",
        "default_primary": "#1D4ED8 (strong blue)",
        "verdict": "The plans are there, but nothing helps visitors choose: no recommended plan, no billing period and pale text everywhere.",
        "fixes": [
            {
                "el": "The four plan cards",
                "problem": "They look identical, so no plan stands out and visitors have to compare everything themselves.",
                "fix": "Highlight Pro: a 2px {{primary}} border, a \"Most popular\" badge and the only filled button on the page.",
            },
            {
                "el": "Prices \"$9\", \"$29\", \"$79\" and \"$$$\"",
                "problem": "30px #DDD numbers with no billing period, and \"$$$\" feels like a joke or a trap.",
                "fix": "Set prices at 40px bold #0F172A and add \"/month\" after each one. Replace \"$$$\" with \"Custom\".",
            },
            {
                "el": "\"Select\" buttons",
                "problem": "Pale #CCD text on #EEF, and \"Select\" doesn't say what happens next.",
                "fix": "Use \"Start free trial\" (if you offer one) and \"Talk to sales\" for Enterprise. Make them 44px tall, outlined in {{primary}}, with Pro's filled.",
            },
        ],
        "notes": {
            "Layout": "Add one line under each plan name saying who it's for: \"For solo makers\", \"For small teams\", \"For growing companies\", \"For large organizations\".",
            "Copy": "\"Plans\" and \"Prices may vary. Terms apply.\" add doubt. Use \"Simple pricing that grows with your team\" and \"Billed monthly. Cancel anytime.\"",
            "Contrast and accessibility": "Feature text is 11px #CCC, well under 4.5:1. Use 15px #334155 with check marks so each list scans quickly.",
            "Spacing": "The 60px gap above each button pulls it away from its plan. Use 32px, and 20px between cards.",
        },
        "works": "Four plans in one row are easy to compare, and the features are in the same order on every card.",
        "chips": ["How do I fix number 1?", "Rewrite the headline", "Why does Pro need a badge?"],
        "fix_details": {
            "1": "**Fix 1: make one plan the obvious choice**\n\n1. Pro card: 2px solid {{primary}} border and a soft shadow (0 12px 30px, 15% opacity of the same color).\n2. Badge: \"Most popular\", 13px bold white on {{primary}}, pill shape, sitting on the card's top edge.\n3. Make Pro's button the only filled one. Keep the others outlined.\n4. Keep all four cards the same height so the highlight is the only difference.",
            "2": "**Fix 2: prices people can read and trust**\n\n1. Price: 40px, weight 800, #0F172A.\n2. Right after it, \"/month\" at 15px #334155 on the same baseline.\n3. Enterprise: \"Custom\" in the same style as the prices.\n4. Under each price, one 15px #64748B line saying who the plan is for.",
            "3": "**Fix 3: buttons that say what happens**\n\n1. Basic, Pro and Team: \"Start free trial\". Enterprise: \"Talk to sales\".\n2. Size: full card width, 44px tall, 10px radius, 15px semibold text.\n3. Pro: filled {{primary}} with white text. Others: 1.5px {{primary}} outline with the label in the same color.\n4. 32px of space between the feature list and the button.",
        },
        "rewrite": "**Headline options**\n\n1. **Simple pricing that grows with your team**\n2. **Pick the plan that fits your team today. Switch anytime.**\n3. **Start free, upgrade when you need more**\n\nPair any of them with: \"Billed monthly. Cancel anytime. All plans include a 14-day free trial.\"",
        "why": "**Why Pro needs a badge**\n\n- **Four equal choices are tiring.** People compare every line and often leave to \"think about it\".\n- **A recommended plan is a shortcut.** \"Most popular\" tells visitors what similar teams picked, so the decision feels safer.\n- **Pro is the natural middle.** Basic is limited and Team is a jump, so Pro is where most small teams land.\n- **One filled button** gives the page a single clear next step.",
    },
]

CAPABILITIES_REPLY = (
    "Hi! I'm Design Reviewer. I give specific feedback on landing pages and app screens.\n\n"
    "- **Review a screenshot.** Attach a PNG or JPG (up to 2 at once) and add a note like \"goal: more signups\" if you want. "
    "You get a one-line verdict, your top 3 fixes in order, notes on layout, copy, contrast and spacing, and what already works.\n"
    "- **Answer follow-ups** about your latest review, like \"how do I fix number 2?\" or \"rewrite the headline\".\n"
    "- **Follow your brand rules** for the whole chat.\n"
    "- **Export the chat** as an action list: a PDF for designers and a zip for coding agents.\n\n"
    "Attach a screenshot to get started."
)

GREETING_REPLY = (
    "Hi! Send me a screenshot of a landing page or app screen and I'll tell you what to fix first, "
    "exactly how to fix it, and what's already working. You can add a note like \"goal: more signups\"."
)

NO_IMAGE_REPLY = (
    "No image arrived with that message. Attach a PNG or JPG screenshot with the paperclip button and I'll review it. "
    "In this demo, pick one of the sample screenshots."
)

BRAND_SAVED_REPLY = (
    "Saved. Every review in this chat will follow your brand rules, and exports will be styled with them:\n\n"
    + "".join(f"- {rule}\n" for rule in BRAND_LIST) + "\n"
    "Ask \"what are my brand rules?\" to check them, or say \"clear my brand rules\" to remove them."
)
BRAND_SHOW_REPLY = f"Your brand rules for this chat: {BRAND_RULES}."
BRAND_NONE_REPLY = "You haven't saved any brand rules in this chat yet. Tell me your brand in your own words, for example \"Brand rules: primary color #0F766E, Fraunces headings, friendly and concise tone\"."
BRAND_CLEARED_REPLY = "Done, your brand rules for this chat are cleared."

EXPORT_CONFIRM_REPLY = (
    "I can export this chat as an action list: a **PDF for designers** and a **zip with Markdown and the screenshots for coding agents**. "
    "Your screenshots, reviews and the action list are kept at private download links for about 24 hours, then deleted. Want me to go ahead?"
)
EXPORT_MAKING_REPLY = "Making your export. It will arrive in a separate message with a PDF link for designers and a zip link for coding agents."
EXPORT_READY = "Your export is ready. These links work for about 24 hours."
EXPORT_NONE_REPLY = "There's nothing to export yet. Send a screenshot for a review first, then ask for the export."

FALLBACK_NOTE = (
    "This demo only has prepared answers, so it can't reply to that. Try one of the suggested questions, "
    "or ask anything in the real agent on ASI:One."
)
UPLOAD_NOTE = (
    "Reviewing your own screenshot needs the real agent, which runs in ASI:One. "
    "In this demo, pick one of the 3 sample screenshots to see the full flow."
)

ENDING_ASK = "Ask me anything about this review, e.g. \"how do I fix number 2?\" or \"rewrite the headline\"."


def review_markdown(s, primary):
    p = lambda t: t.replace("{{primary}}", primary)
    out = [f"**Verdict:** {p(s['verdict'])}", "", "**Top 3 fixes**", ""]
    for i, f in enumerate(s["fixes"], 1):
        out.append(f"{i}. **{p(f['el'])}:** {p(f['problem'])} **Fix:** {p(f['fix'])}")
    out.append("")
    for k, v in s["notes"].items():
        out.append(f"**{k}:** {p(v)}")
        out.append("")
    out.append(f"**What works:** {p(s['works'])}")
    return "\n".join(out)


if __name__ == "__main__":
    import json, os, sys
    root = sys.argv[1]
    data = {
        "agentAddress": AGENT_ADDRESS,
        "agentverseUrl": AGENTVERSE_URL,
        "asiOneUrl": ASI_ONE_URL,
        "brandRules": BRAND_RULES,
        "brand": BRAND,
        "samples": SAMPLES,
        "replies": {
            "capabilities": CAPABILITIES_REPLY,
            "greeting": GREETING_REPLY,
            "noImage": NO_IMAGE_REPLY,
            "brandSaved": BRAND_SAVED_REPLY,
            "brandShow": BRAND_SHOW_REPLY,
            "brandNone": BRAND_NONE_REPLY,
            "brandCleared": BRAND_CLEARED_REPLY,
            "exportConfirm": EXPORT_CONFIRM_REPLY,
            "exportMaking": EXPORT_MAKING_REPLY,
            "exportReady": EXPORT_READY,
            "exportNone": EXPORT_NONE_REPLY,
            "fallback": FALLBACK_NOTE,
            "upload": UPLOAD_NOTE,
            "endingAsk": ENDING_ASK,
        },
    }
    os.makedirs(os.path.join(root, "js"), exist_ok=True)
    with open(os.path.join(root, "js", "data.js"), "w", encoding="utf-8") as fh:
        fh.write("// Generated from build/content.py. Sample content for the simulated demo.\n")
        fh.write("window.DR_DATA = " + json.dumps(data, ensure_ascii=False, indent=1) + ";\n")
    print("data.js written")
