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
    const page = await browser.newPage({viewport:{width:1150,height:800}});
    page.setDefaultTimeout(12000);
    const origin="http://127.0.0.1:9187";
    const shot = async name => {
      if (process.env.SCREEN_DIR) await page.screenshot({path:path.join(process.env.SCREEN_DIR,name+".png"),fullPage:true});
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
    await shot("v2");
    await page.setViewportSize({width:390,height:844});
    assert(await page.evaluate(()=>document.body.scrollWidth<=window.innerWidth));
    await shot("v2-mobile");
    await approve.click();
    let statuses=[];
    await page.route("**/agentgate/requests/*/simulate", async route=>{
      const attempts=await Promise.all(Array.from({length:4},()=>route.fetch()));
      statuses=attempts.map(result=>result.status()).sort();
      await route.fulfill({response:attempts.find(result=>result.ok()) ?? attempts[0]});
    });
    await page.getByText("Generate report").click();
    await page.getByText(/No changes applied/).waitFor();
    assert.deepEqual(statuses,[200,409,409,409]);
    await page.getByText("View request trace").click();
    await page.getByText("simulated",{exact:true}).first().waitFor();
    await page.getByText(/Gateway activity ·/).waitFor();
    await page.getByText("Close session").click();
    await page.getByText("Sign in as reviewer").waitFor();
    console.log("Reviewer sign-in, workspace, mobile, single-use report and audit passed");
  } finally { await browser.close(); }
})().catch(e=>{console.error(e.message.split("Call log")[0]);process.exitCode=1;});
