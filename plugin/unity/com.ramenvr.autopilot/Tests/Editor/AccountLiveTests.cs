// The account frame over a real connection, against Tests~/account_standin.py (a stand-in agent service): the
// welcome's "account" feature, the account frame, and the frame asked for again. Ignored unless RG_STANDIN_URL names
// the stand-in (account_standin.py sets it for the editor it starts).

using System;
using System.Collections;
using System.Collections.Generic;
using NUnit.Framework;
using UnityEngine.TestTools;

namespace Autopilot.Playtest.Tests
{
    public class AccountLiveTests
    {
        sealed class Host : IPlaytestHost
        {
            public string HostName => "editor";
            public string ProjectDir => "";
            public string ProjectId => "";
            public bool SessionRunning => false;
            public bool WantsInspection => false;
            public bool Session(PlaytestClient client, long id, string action, Dictionary<string, object> args) => false;
            public bool Export(string dir, Action<int?, string> done) => false;
            public void Exit(int code) { }
            public string ReportDir() => System.IO.Path.GetTempPath();
        }

        static IEnumerator Until(PlaytestClient c, Func<bool> done, string what, double seconds = 10)
        {
            var end = DateTime.UtcNow.AddSeconds(seconds);
            while (!done())
            {
                if (DateTime.UtcNow > end) Assert.Fail("Timed out waiting for " + what);
                c.Tick();
                yield return null;
            }
        }

        [UnityTest]
        public IEnumerator TheAccountFrame()
        {
            var url = Environment.GetEnvironmentVariable("RG_STANDIN_URL");
            if (string.IsNullOrEmpty(url)) Assert.Ignore("RG_STANDIN_URL isn't set: run Tests~/account_standin.py");
            var c = new PlaytestClient(new Host());
            try
            {
                c.Connect(url);
                yield return Until(c, () => c.CanAskAccount && c.Account != null, "the welcome and the account frame");
                Assert.AreEqual(AccountInfo.ModeOwnKeys, c.Account.Mode);
                Assert.AreEqual("••••3c2e", c.Account.LlmKey);
                Assert.AreEqual(CodingAgents.Codex, c.Account.CodingAgent);
                Assert.AreEqual(LlmProviders.OpenAI, c.Account.LlmProvider);
                var version = c.AccountVersion;
                c.AskAccount();
                yield return Until(c, () => c.AccountVersion != version, "the account asked for");
            }
            finally
            {
                c.Shutdown();
            }
        }
    }
}
