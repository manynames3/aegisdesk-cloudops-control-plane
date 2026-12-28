const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { createHmac } = require("node:crypto");

// The disposable Keycloak realm uses a fresh synthetic TOTP credential per run.
function reviewerCode(seed) {
  const step=Buffer.alloc(8);
  step.writeBigUInt64BE(BigInt(Math.floor(Date.now()/30000)));
  const mac=createHmac("sha1",seed).update(step).digest();
  return String((mac.readUInt32BE(mac[19]&15)&0x7fffffff)%1000000).padStart(6,"0");
}
const path = require("node:path");

(async () => {
  const browser = await chromium.launch({channel:process.env.BROWSER_CHANNEL || "chrome"});
  try {
    const desktop = {width:1260,height:875};
    const page = await browser.newPage({viewport:desktop});
    page.setDefaultTimeout(12000);
    const origin="http://127.0.0.1:9187";
    const shot = async (name, fullPage=false) => {
      if (!process.env.SCREEN_DIR) return;
      await page.evaluate(async () => {
        await document.fonts.ready;
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      });
      await page.screenshot({path:path.join(process.env.SCREEN_DIR,name+".png"),fullPage,animations:"disabled"});
    };
    await page.goto(origin+"/gateway");
    await page.getByText("Sign in as reviewer").click();
    await page.locator("#username").waitFor();
    assert.equal(new URL(page.url()).origin,"http://127.0.0.1:8188");
    await page.locator("#username").fill("reviewer");
    await page.locator("#password").fill(fs.readFileSync(path.join(process.argv[2],"reviewer"),"utf8").trim());
    await page.locator("#kc-login").click();
    if(process.env.AGENTGATE_TEST_RUN){
      await page.locator("#otp").waitFor();
      assert.equal(new URL(page.url()).origin,"http://127.0.0.1:8188");
      assert.equal(await page.getByText(/Workspace settings/).count(),0);
      const seed=fs.readFileSync(path.join(process.argv[2],"test-otp"));
      await page.locator("#otp").fill(reviewerCode(seed));
      await page.locator("#kc-login").click();
    }
    await page.waitForURL(origin+"/gateway*");
    await page.getByText(/Workspace settings/).click();
    await page.getByText(/PostgreSQL/).waitFor();
    assert.equal(page.url(),origin+"/gateway");
    if(process.env.AGENTGATE_TEST_RUN)console.log("Keycloak password, TOTP and reviewer ACR validation passed");
    const approve=page.getByRole("button",{name:"Approve simulation"});
    await approve.waitFor();
    await page.getByText(/Policy evidence · 11/).waitFor();
    const state=page.locator("article").getByRole("status");
    assert.match(await state.innerText(), /pending.*Terraform policy blocked/i);
    await shot("v2-workspace",true);
    await page.getByText(/Workspace settings/).click();
    await shot("v2");
    for (const width of [320,390]) {
      await page.setViewportSize({width,height:844});
      assert(await page.evaluate(()=>document.body.scrollWidth<=window.innerWidth));
      const cards = page.locator("aside button[aria-pressed]");
      assert(await cards.count() > 0);
      assert(await cards.evaluateAll(items=>items.every(item=>
        item.scrollHeight <= item.clientHeight && item.scrollWidth <= item.clientWidth
      )), "Review queue labels overflow their cards at width " + width);
    }
    await shot("v2-mobile",true);
    await approve.click();
    let statuses=[];
    await page.route("**/agentgate/requests/*/simulate", async route=>{
      const attempts=await Promise.all(Array.from({length:4},()=>route.fetch()));
      statuses=attempts.map(result=>result.status()).sort();
      await route.fulfill({response:attempts.find(result=>result.ok()) ?? attempts[0]});
    });
    await page.getByText("Generate report").waitFor();
    assert.match(await state.innerText(), /approved.*Terraform policy blocked/i);
    await page.getByText("Generate report").click();
    await page.getByText(/No changes applied/).waitFor();
    assert.deepEqual(statuses,[200,409,409,409]);
    console.log("Concurrent simulation HTTP responses",statuses.join(", "));
    assert.match(await state.innerText(), /simulated.*Terraform policy blocked/i);
    await page.setViewportSize({...desktop,height:850});
    await page.evaluate(()=>window.scrollTo(0,0));
    await shot("v2-report");
    await page.getByText("View request trace").click();
    await page.getByText("simulated",{exact:true}).first().waitFor();
    await page.getByText(/Gateway activity ·/).waitFor();
    const outcomes=await page.locator("details summary span").allTextContents();
    assert.equal(outcomes.filter(x=>x==="simulated").length,1);
    assert(outcomes.includes("approved"));
    assert.equal(outcomes.filter(x=>x==="blocked").length,3);
    await shot("v2-trace",true);
    await page.getByText("Close session").click();
    await page.getByText("Sign in as reviewer").waitFor();
    console.log("Reviewer sign-in, workspace, mobile, single-use report and audit passed");
  } finally { await browser.close(); }
})().catch(e=>{console.error(e.message.split("Call log")[0]);process.exitCode=1;});
