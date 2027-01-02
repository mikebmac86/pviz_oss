// SPDX-License-Identifier: AGPL-3.0-only
// The viewer's fixed markup (it contains nothing from a slice). Element ids are scoped to one viewer per page.
export const TEMPLATE = `
    <main class="stage" id="stage">
      <canvas id="canvas" tabindex="0"
        aria-label="3D view of the slice. Drag to rotate, scroll to zoom, arrow keys rotate, plus and minus zoom. The file list next to it holds the same files."></canvas>
      <div class="hud" id="hud" hidden>
        <h1 id="title"></h1>
        <p id="subtitle"></p>
        <p id="badge" class="badge" hidden></p>
      </div>
      <div class="empty" id="empty">
        <p><strong>Load a PViz slice</strong></p>
        <p id="emptyHelp">Pick a sample, choose a file, or drop a slice here. The file is read in your browser; nothing is uploaded.</p>
      </div>
      <p class="hint" id="hint" hidden>Drag to rotate · scroll to zoom · hover for the file · click for details · double-click to reset</p>
      <div id="key" class="key" aria-hidden="true" hidden></div>
      <div id="tip" class="tip" role="tooltip" hidden></div>
      <aside id="card" class="card" hidden aria-label="File details">
        <button id="cardClose" class="close" type="button" aria-label="Close details">×</button>
        <div id="cardBody"></div>
      </aside>
    </main>

    <aside class="panel" aria-label="Controls">
      <section>
        <h2>Slice</h2>
        <label for="sample">Sample</label>
        <select id="sample"><option value="">Choose a sample…</option></select>
        <p id="sampleNote" class="muted" hidden></p>
        <div id="detailRow" hidden>
          <label for="detail">Detail</label>
          <select id="detail"></select>
        </div>
        <div id="overlayRow" hidden>
          <label for="overlay">Overlay</label>
          <select id="overlay"></select>
          <p id="overlayNote" class="muted" hidden></p>
        </div>
        <div id="fileBlock">
          <label for="file">Or your own file</label>
          <input id="file" type="file" accept=".json,application/json">
        </div>
        <p id="message" class="message" role="alert" hidden></p>
      </section>

      <section id="controls" hidden>
        <h2>View</h2>
        <div class="row">
          <div><label for="colorBy">Colour by</label>
            <select id="colorBy">
              <option value="group" selected>Zone (group)</option>
              <option value="side">Side (both-directions slices)</option>
              <option value="language">Language</option>
              <option value="directory">Directory</option>
              <option value="cycle">Import cycle</option>
              <option value="depth">Distance</option>
              <option value="role">What it is (node roles)</option>
              <option value="overlay" disabled>Overlay</option>
            </select></div>
          <div><label for="sizeBy">Size by</label>
            <select id="sizeBy">
              <option value="sloc">Lines of code</option>
              <option value="uniform">Same size</option>
            </select></div>
        </div>
        <div class="row">
          <div><label for="edges">Connections</label>
            <select id="edges">
              <option value="all">All</option>
              <option value="focus">Selected only</option>
              <option value="none">Hide</option>
            </select></div>
          <div id="depthBox"><label for="depth">Show up to <output id="depthOut"></output> <span id="depthUnit">steps</span></label>
            <input id="depth" type="range" min="0" max="2" step="1" value="2"></div>
        </div>
        <div class="row">
          <div><label for="names">Node names</label>
            <select id="names">
              <option value="auto">Selection and neighbours</option>
              <option value="all">Every node</option>
              <option value="none">None</option>
            </select></div>
        </div>
        <div class="row" id="viewRow" hidden>
          <div><label for="view">View</label>
            <select id="view"></select></div>
        </div>
        <div class="row" id="cycleRow" hidden>
          <div><label for="cycle">Import loop</label>
            <select id="cycle"></select></div>
        </div>
        <p id="cycleNote" class="muted" hidden></p>
        <div class="row">
          <div><label for="groupBy">Group files by</label>
            <select id="groupBy">
              <option value="directory">Directory</option>
              <option value="file">File</option>
              <option value="language">Language</option>
              <option value="cycle">Import cycle</option>
              <option value="none">No grouping (spread evenly)</option>
            </select></div>
          <div><label for="levels">Directory levels</label>
            <select id="levels">
              <option value="auto">Auto</option>
              <option value="1">1</option><option value="2">2</option><option value="3">3</option>
              <option value="4">4</option><option value="5">5</option><option value="6">6</option>
            </select></div>
        </div>
        <div class="row">
          <div><label for="nodeScale">Node size <output id="nodeScaleOut">1.0×</output></label>
            <input id="nodeScale" type="range" min="0.4" max="3" step="0.1" value="1"></div>
          <div><label for="edgeBold">Edge boldness <output id="edgeBoldOut">1.0×</output></label>
            <input id="edgeBold" type="range" min="0.2" max="3" step="0.1" value="1"></div>
        </div>
        <div class="checks">
          <label><input id="halos" type="checkbox" checked> Outline and name the groups</label>
          <label><input id="labels" type="checkbox" checked> Name the neighbours of a selection</label>
          <label><input id="rings" type="checkbox" checked> Show the distance shells</label>
          <label><input id="spin" type="checkbox"> Turn slowly</label>
          <label><input id="showKey" type="checkbox" checked> Show the key on the view</label>
          <label id="sourceRow" hidden><input id="showSource" type="checkbox" checked> Show source files</label>
          <label id="softRow" hidden><input id="showSoft" type="checkbox"> Also show links that do not count toward the loop</label>
          <label id="testRow" hidden><input id="showTests" type="checkbox" checked> Show test files</label>
          <label id="mineNamesRow" hidden><input id="mineNames" type="checkbox" checked> Name the packages</label>
          <label id="followRow" hidden><input id="follow" type="checkbox" checked> Files follow their mine when it is moved</label>
        </div>
        <div class="row buttons">
          <button id="reset" type="button">Reset view</button>
          <button id="png" type="button">Save image</button>
        </div>
      </section>

      <section id="legendBox" hidden>
        <h2>Legend</h2>
        <ul id="legend" class="legend"></ul>
      </section>

      <section id="packagesBox" hidden>
        <h2>Packages</h2>
        <p id="pkgNote" class="muted"></p>
        <button id="pkgAll" type="button" disabled>Show all packages</button>
        <ul id="pkgs" class="legend pkgs"></ul>
      </section>

      <section id="groupsBox" hidden>
        <h2>Groups</h2>
        <p id="groupsNote" class="muted"></p>
        <ul id="groups" class="legend groups"></ul>
      </section>

      <section id="listBox" hidden>
        <h2>Files</h2>
        <label for="search">Find a file</label>
        <input id="search" type="search" placeholder="part of a path" autocomplete="off">
        <ul id="list" class="list"></ul>
        <p id="listMore" class="muted" hidden></p>
      </section>
    </aside>
  
`;
