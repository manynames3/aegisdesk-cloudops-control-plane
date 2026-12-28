const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const path = require("node:path");

(async () => {
  const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || "chrome" });
  try {
    const page = await browser.newPage({viewport: {width: 1380, height: 940}});
    page.setDefaultTimeout(8000);
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    await page.goto("http://127.0.0.1:3187");
    await page.getByLabel("Reviewer credential").setInputFiles(path.join(process.argv[2],"reviewer.token"));
    const approve = page.getByRole("button",{name:"Approve simulation"});
    await approve.waitFor();
    const shot = async name => {
      if (process.env.SCREEN_DIR) await page.screenshot({path:path.join(process.env.SCREEN_DIR,name+".png"),fullPage:true});
    };
    await shot("review");
    await page.setViewportSize({width:390,height:844});
    await shot("mobile");
    assert.equal(await page.evaluate(()=>document.body.scrollWidth <= window.innerWidth), true);
    await page.setViewportSize({width:1380,height:940});
    await approve.focus();
    await page.keyboard.press("Enter");
    await page.getByRole("button",{name:"Generate report"}).click();
    await page.getByText(/No changes applied/).waitFor();
    await shot("report");
    await page.getByRole("button",{name:"View request trace"}).click();
    await page.locator("summary").filter({hasText:"simulated"}).first().click();
    const activity = page.getByRole("region",{name:"Gateway activity"});
    await activity.getByText("Peak latency").waitFor();
    assert.ok(Number(await activity.locator("dd").first().textContent()) > 0);
    await shot("trace");
    await page.setViewportSize({width:390,height:844});
    assert.equal(await page.evaluate(()=>document.body.scrollWidth <= window.innerWidth), true);
    await shot("mobile-trace");
    await page.getByRole("button",{name:"Review queue"}).click();
    await page.getByText(/No changes applied/).waitFor();
    assert.deepEqual(errors,[]);
    console.log("Reviewer sign-in, mobile width, keyboard approval, report and trace passed");
  } finally {
    await browser.close();
  }
})().catch(e=>{console.error(e);process.exitCode=1});
