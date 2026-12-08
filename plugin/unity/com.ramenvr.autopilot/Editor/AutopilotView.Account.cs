// The Settings page's account card (at its top): how Autopilot runs on this computer, from the agent service's account
// frame (docs/protocol.md, Account) and preferences.json: through Aura (the email, what Autopilot billed this period,
// Aura's words when the team is out of credits with Add credits, Sign out with an inline confirm), the Aura app, BYOK
// (the saved keys' endings), or not set up; an ended Aura sign-in is signed in again in place (the same browser sign-in
// as the first-run setup's, AutopilotView.Setup.cs).

using UnityEngine.UIElements;
using static Autopilot.Playtest.Editor.AutopilotUI;

namespace Autopilot.Playtest.Editor
{
    public sealed partial class AutopilotView
    {
        bool signOutConfirm;

        static void AccountHead(VisualElement card, string tag, string tone)
        {
            var head = Row("wrap");
            head.Add(Lbl("Account"));
            var t = Tag(tag, tone);
            t.style.marginLeft = 8;
            head.Add(t);
            card.Add(head);
        }

        /// <summary>The card's title (15 / 500) and a line under it, each when there is one.</summary>
        static void AccountBody(VisualElement card, string title, string line, string lineClasses = "t-sec2")
        {
            if (!string.IsNullOrEmpty(title)) card.Add(Para(title, "big breaks"));
            if (!string.IsNullOrEmpty(line)) card.Add(Para(line, lineClasses));
        }

        /// <summary>The card's buttons (small, 6 apart); ruled: under a rule, as on the Account card.</summary>
        static VisualElement AccountButtons(VisualElement card, bool ruled = true)
        {
            var buttons = Box("buttons" + (ruled ? " ruled" : ""));
            if (!ruled) buttons.style.paddingTop = 2;
            card.Add(buttons);
            return buttons;
        }

        /// <summary>"Billing period (Oct 1 – Oct 31): $12.34 USD", the amount in mono (nothing when the account frame
        /// had no bill, or isn't a signed-in Aura account).</summary>
        static void BillLines(VisualElement card, AccountInfo account)
        {
            var bill = account != null && account.Mode == AccountInfo.ModeAura && account.SignedIn ? account.Bill : null;
            if (bill == null) return;
            var row = Box("bill-row bill-line");
            var text = bill.Line ?? "";
            var cut = text.LastIndexOf(": ", System.StringComparison.Ordinal);
            if (cut > 0)
            {
                row.Add(Para(text.Substring(0, cut + 1), "t-sec breaks"));
                row.Add(L(text.Substring(cut + 2), "mono t-sec bill-amount"));
            }
            else row.Add(Para(text, "t-sec breaks"));
            card.Add(row);
        }

        public const string AddCredits = "Add credits";

        /// <summary>Aura's words while the team has no credits left for a run (a signed-in Aura account's
        /// out_of_credits), or null.</summary>
        public static AccountCredits CreditsNotice(AccountInfo account)
        {
            return account != null && account.Mode == AccountInfo.ModeAura && account.SignedIn ? account.OutOfCredits : null;
        }

        /// <summary>Opens the page Aura names to add credits on, in the browser.</summary>
        static VisualElement AddCreditsButton(string url, string classes)
        {
            return Btn(AddCredits, () => UnityEngine.Application.OpenURL(url), classes);
        }

        /// <summary>Aura's out-of-credits words in red, under the bill (nothing while the team has credits).</summary>
        static void CreditsLine(VisualElement card, AccountInfo account)
        {
            var credits = CreditsNotice(account);
            if (credits != null) card.Add(Para(AutopilotText.Breakable(credits.Message), "t-red breaks credits-line"));
        }

        /// <summary>Add credits, first in the card's buttons, when Aura names where (nothing otherwise).</summary>
        static void CreditsButton(VisualElement buttons, AccountInfo account)
        {
            var credits = CreditsNotice(account);
            if (credits != null && credits.Url.Length > 0) buttons.Add(AddCreditsButton(credits.Url, "primary small"));
        }

        static VisualElement SmallSpinner()
        {
            var s = new Spinner();
            s.style.marginRight = 8;
            return s;
        }

        public const string ServiceRunning = "Agent service: running";

        /// <summary>The agent service's state in a line (a square dot, the words, its address or what to do), under
        /// the account in every mode but the Aura app.</summary>
        static VisualElement ServiceLine()
        {
            var row = Box("account-line wrap");
            void Words(string text, string classes = "account-words")
            {
                row.Add(Para(text, classes + " grow breaks"));
            }
            switch (AgentService.Current)
            {
                case AgentService.Phase.Running:
                {
                    row.Add(Dot(Success, 6));
                    row.Add(L(ServiceRunning, "account-words"));
                    row.Add(L(AgentService.Url, "account-url nowrap"));
                    break;
                }
                case AgentService.Phase.Starting:
                    row.Add(SmallSpinner());
                    Words("Starting the agent service…");
                    break;
                case AgentService.Phase.Installing:
                    row.Add(SmallSpinner());
                    Words("Installing the agent service…");
                    break;
                case AgentService.Phase.NotInstalled:
                    row.Add(Dot(Amber, 6));
                    Words("Agent service: not installed", "account-words t-amber");
                    row.Add(Btn("Install", AgentService.Install, "small"));
                    break;
                case AgentService.Phase.NoInstaller:
                    row.Add(Dot(Amber, 6));
                    Words("Agent service: not installed", "account-words t-amber");
                    break;
                case AgentService.Phase.Failed:
                case AgentService.Phase.InstallFailed:
                    row.Add(Dot(Red, 6));
                    Words(ServiceDidntStart, "account-words t-red");
                    row.tooltip = AgentService.Problem ?? "";
                    row.Add(Btn(ViewLogs, AgentService.OpenLog, "small"));
                    break;
                default:
                    row.Add(Dot(Muted, 6));
                    Words("Agent service: starts when Autopilot connects");
                    break;
            }
            return row;
        }

        /// <summary>What the account card shows: aura_app | aura | signed_out | own_keys (BYOK) | none.</summary>
        public static string AccountCornerKind(AccountInfo account, string access, bool useWithAura) => "own_keys";

        VisualElement AccountCorner()
        {
            var card = Card("plate stack-10 account");
            AccountHead(card, "Local", "muted");
            AccountBody(card, "Local agent setup", null);
            var account = EditorHost.Client?.Account;
            if (account != null && account.HasKeys)
                card.Add(Para("Saved on this computer: " + account.KeysLine(), "keys-line breaks"));
            card.Add(ServiceLine());
            AccountButtons(card).Add(RerunSetupButton("small"));
            return card;
        }

        /// <summary>The BYOK account card's title.</summary>
        public const string OwnKeysTitle = "Your own keys";
    }
}
