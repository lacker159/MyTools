// Development test only. Run with jsdom installed, passing a capture directory.
const fs = require("node:fs"),
  assert = require("node:assert/strict"),
  { JSDOM } = require("jsdom");
const file = (name) => fs.readFileSync(process.argv[2] + "/" + name, "utf8");
(async () => {
  const data = JSON.parse(file("summary.json"));
  for (const shared of [false, true]) {
    const html = file(shared ? "report_share.html" : "report.html");
    if (shared)
      for (const secret of [
        ...Object.values(data.identifiers),
        ...data.packages.map((x) => JSON.stringify(x.package_name)),
        ...data.network_and_runtime.ipv4_interfaces.map((x) => x.cidr),
      ])
        if (secret && secret.length >= 7) assert(!html.includes(secret), "unexpected private value");
    const dom = new JSDOM(html, {
      runScripts: "dangerously",
      beforeParse(w) {
        w.requestAnimationFrame = (fn) => fn();
        w.HTMLDialogElement.prototype.showModal = function () {
          this.open = true;
        };
      },
    });
    const doc = dom.window.document,
      $ = (x) => doc.getElementById(x);
    assert($("screen") && $("network") && $("resources"));
    assert(!$("root").textContent?.includes("undefined"));
    for (const a of doc.querySelectorAll('a[href^="#"]')) assert($(a.hash.slice(1)));
    // jsdom has no layout engine. Simulate different sticky bar heights and scroll positions.
    const w = dom.window,
      rail = doc.querySelector("aside"),
      header = doc.querySelector("header");
    const sections = [...doc.querySelectorAll("#root > section")];
    const anchors = [...doc.querySelectorAll("nav a")];
    assert.deepEqual(
      anchors.map((a) => a.hash.slice(1)),
      sections.map((s) => s.id),
    );
    const restore = [];
    function override(el, key, value) {
      const old = Object.getOwnPropertyDescriptor(el, key);
      restore.push(() => (old ? Object.defineProperty(el, key, old) : delete el[key]));
      Object.defineProperty(el, key, { value, configurable: true });
    }
    override(doc.documentElement, "scrollHeight", sections.length * 480 + 900);
    sections.forEach((node, i) =>
      override(node, "getBoundingClientRect", () => ({ top: i * 480 + 120 - w.scrollY })),
    );
    for (const [sticky, height] of [
      [header, 68],
      [rail, 52],
      [null, 0],
    ]) {
      header.style.position = sticky === header ? "sticky" : "static";
      rail.style.position = sticky === rail ? "sticky" : "fixed";
      if (sticky) override(sticky, "offsetHeight", height);
      w.dispatchEvent(new w.Event("resize"));
      assert.equal(doc.documentElement.style.getPropertyValue("--anchor-top"), height + 16 + "px");
      for (const [i, node] of sections.entries()) {
        w.scrollY = i * 480 + 120 - height - 16;
        w.dispatchEvent(new w.Event("scroll"));
        assert.equal(doc.querySelector('nav a[aria-current="location"]').hash, "#" + node.id);
        assert.equal(doc.querySelectorAll("nav .active").length, 1);
      }
    }
    restore.reverse().forEach((fn) => fn());
    header.style.removeProperty("position");
    rail.style.removeProperty("position");
    w.scrollY = 0;
    if (shared) {
      assert(!html.includes("data:image/png;base64,iVBOR"));
      assert(!$("trends") && !$("gallery") && !$("processes"));
    } else if (data.performance) {
      const profile = data.performance;
      assert.equal($("procRows").children.length, profile.processes.length);
      assert.equal(doc.querySelectorAll("[data-frame]").length, profile.frames.length);
      assert($("point-cpu"));
      assert.equal(+$("timeSlider").max, profile.points.length - 1);
      if (profile.planned_seconds === 60) {
        assert.equal(profile.points.length, 60);
        assert.equal(doc.querySelectorAll('[data-chart="cpu"] circle').length, 60);
        assert(doc.querySelectorAll('[data-chart="cpu"] .tick').length <= 7);
        for (const i of [0, 29, 59]) {
          $("timeSlider").value = i;
          $("timeSlider").oninput({ target: $("timeSlider") });
          assert.equal($("timeRead").textContent, "+" + profile.points[i].t.toFixed(2) + " s");
        }
      }
      $("ioSeries").click();
      assert($("point-wait"));
      $("mainSeries").click();
      if (profile.frames.length) {
        $("forward").click();
        assert.equal($("scrub").value, String(1 % profile.frames.length));
        if (profile.monkey?.paths?.length) {
          $("showTrace").click();
          assert.equal($("overlay").querySelectorAll("circle").length, profile.monkey.paths.length);
          assert(!$("overlay").hidden);
          $("showTrace").click();
        }
        doc.querySelector("[data-frame]").click();
        assert($("nextFrame"));
        $("nextFrame").click();
        assert(doc.querySelector(".zoom").src.startsWith("data:image/png;base64,iVBOR"));
      }
      doc.querySelector('[data-proc="rss"]').click();
      assert.equal(
        +$("procRows").rows[0].cells[5].textContent,
        Math.max(...profile.processes.map((p) => p.rss)),
      );
      $("procQuery").value = "__absent__";
      $("procQuery").oninput();
      assert($("procRows").textContent.includes("没有匹配"));
      $("procReset").click();
    }
    if (!shared) {
      const num = () => $("rows").children.length;
      assert.equal(num(), data.packages.length);
      $("sdk").value = "34";
      $("sdk").oninput();
      assert.equal(num(), data.packages.filter((x) => x.target_sdk === 34).length);
      $("clear").click();
      $("kind").value = "third";
      $("kind").oninput();
      assert.equal(num(), data.packages_summary.third_party_count);
      $("clear").click();
      $("query").value = "__absent__";
      $("query").oninput();
      assert.equal(num(), 0);
      $("clear").click();
      doc.querySelector("[data-index]")?.click();
      assert($("pkgcopy"));
      $("diff").click();
      await $("base").onchange({ target: { files: [{ text: async () => file("summary.json") }] } });
      assert($("result").textContent.includes("共 0 项差异"));
    } else {
      assert(!$("apps") && !$("private"));
    }
    console.log(shared ? "share OK" : "full OK");
    dom.window.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
