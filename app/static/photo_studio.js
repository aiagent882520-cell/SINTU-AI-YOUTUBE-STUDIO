const $ = id => document.getElementById(id);
let photos = [], albums = [], filter = "All", selected = null, image = null;
let rotation = 0, horizontal = false, vertical = false, crop = false;
const filters = ["All", "Favorites", "Characters", "Locations", "Thumbnails", "Trash"];

async function api(url, options = {}) {
  const response = await fetch(url, {credentials: "same-origin", ...options});
  if (!response.ok) throw Error((await response.json()).detail || response.status);
  return response.json();
}
const post = (url, data) => api(url, {
  method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(data)
});
function handle(fn) {
  return async () => {
    try { await fn(); } catch (error) { $("status").textContent = error.message; }
  };
}
function button(parent, label, action) {
  const el = document.createElement("button");
  el.textContent = label;
  el.onclick = handle(action);
  parent.append(el);
}
async function load() {
  const data = await api("/api/photos");
  photos = data.photos;
  albums = data.albums;
  const old = $("albums").value;
  $("albums").replaceChildren(new Option("All albums", ""));
  albums.forEach(a => $("albums").add(new Option(a.name, a.id)));
  $("albums").value = old;
  render();
}
async function update(id, data) {
  await post("/api/photos/" + id + "/update", data);
  await load();
}
function render() {
  const gallery = $("gallery");
  gallery.replaceChildren();
  const query = $("search").value.toLowerCase();
  let day = "";
  photos.filter(p => {
    if (Boolean(p.trash) !== (filter === "Trash")) return false;
    if (filter === "Favorites" && !p.favorite) return false;
    if (!["All", "Favorites", "Trash"].includes(filter) && p.category !== filter) return false;
    if ($("albums").value && p.album !== $("albums").value) return false;
    return (p.title + " " + p.category).toLowerCase().includes(query);
  }).forEach(p => {
    const date = p.created.slice(0, 10);
    if (date !== day) {
      day = date;
      const heading = document.createElement("h3");
      heading.textContent = day;
      gallery.append(heading);
    }
    const card = document.createElement("article");
    card.className = "photo";
    const img = document.createElement("img");
    img.src = "/api/photos/" + p.id + "/file";
    img.alt = p.title;
    card.append(img);
    const title = document.createElement("p");
    title.textContent = p.title;
    card.append(title);
    if (p.trash) {
      button(card, "Restore", () => update(p.id, {trash: false}));
      button(card, "Delete forever", () => confirm("Delete permanently?") && update(p.id, {permanent: true}));
    } else {
      button(card, p.favorite ? "Unstar" : "Star", () => update(p.id, {favorite: !p.favorite}));
      button(card, "Trash", () => update(p.id, {trash: true}));
      button(card, "Edit", () => edit(p));
      const album = document.createElement("select");
      album.add(new Option("No album", ""));
      albums.forEach(a => album.add(new Option(a.name, a.id)));
      album.value = p.album || "";
      album.onchange = handle(() => update(p.id, {album: album.value}));
      card.append(album);
      ["avatar", "i2v", "timeline"].forEach(mode => {
        button(card, "Send to " + mode, () => {
          location.href = "/studio-flow?photo=" + p.id + "&target=" + mode;
        });
      });
    }
    gallery.append(card);
  });
}
filters.forEach(name => button($("filters"), name, () => {filter = name; render();}));
$("search").oninput = render;
$("albums").onchange = render;
$("upload").onchange = handle(async () => {
  for (const file of $("upload").files) {
    const data = new FormData();
    data.append("photo", file);
    data.append("title", file.name);
    data.append("category", $("category").value);
    await api("/api/photos", {method: "POST", body: data});
  }
  $("upload").value = "";
  await load();
});
$("newAlbum").onclick = handle(async () => {
  const name = prompt("Album name");
  if (name) { await post("/api/photos/albums", {name}); await load(); }
});
$("renameAlbum").onclick = handle(async () => {
  const id = $("albums").value, name = prompt("New album name");
  if (id && name) { await post("/api/photos/albums", {id, name}); await load(); }
});
$("deleteAlbum").onclick = handle(async () => {
  const id = $("albums").value;
  if (id && confirm("Delete album? Photos remain.")) {
    await post("/api/photos/albums", {id, delete: true});
    $("albums").value = "";
    await load();
  }
});
async function edit(photo) {
  selected = photo;
  image = new Image();
  image.src = "/api/photos/" + photo.id + "/file";
  await image.decode();
  reset();
  $("editor").hidden = false;
  $("editor").scrollIntoView();
}
function reset() {
  rotation = 0; horizontal = false; vertical = false; crop = false;
  ["brightness", "contrast", "saturation"].forEach(id => $(id).value = 100);
  $("warmth").value = 0;
  draw();
}
function draw() {
  if (!image) return;
  const canvas = $("canvas"), ctx = canvas.getContext("2d");
  const w = crop ? image.width * 0.8 : image.width;
  const h = crop ? image.height * 0.8 : image.height;
  const swap = rotation % 180 !== 0;
  canvas.width = swap ? h : w;
  canvas.height = swap ? w : h;
  ctx.translate(canvas.width / 2, canvas.height / 2);
  ctx.rotate(rotation * Math.PI / 180);
  ctx.scale(horizontal ? -1 : 1, vertical ? -1 : 1);
  ctx.filter = "brightness(" + $("brightness").value + "%) contrast(" + $("contrast").value +
    "%) saturate(" + $("saturation").value + "%) sepia(" + $("warmth").value + "%)";
  ctx.drawImage(image, (image.width-w)/2, (image.height-h)/2, w, h, -w/2, -h/2, w, h);
}
$("rotate").onclick = () => {rotation += 90; draw();};
$("flipH").onclick = () => {horizontal = !horizontal; draw();};
$("flipV").onclick = () => {vertical = !vertical; draw();};
$("crop").onclick = () => {crop = !crop; draw();};
$("reset").onclick = reset;
$("auto").onclick = () => {
  $("brightness").value = 108; $("contrast").value = 110; $("saturation").value = 110; draw();
};
["brightness", "contrast", "saturation", "warmth"].forEach(id => $(id).oninput = draw);
$("save").onclick = handle(async () => {
  const blob = await new Promise(resolve => $("canvas").toBlob(resolve, "image/png"));
  const data = new FormData();
  data.append("photo", blob, "edited.png");
  data.append("title", selected.title + " copy");
  data.append("category", selected.category);
  data.append("parent", selected.id);
  await api("/api/photos", {method: "POST", body: data});
  await load();
});
$("download").onclick = () => {
  const a = document.createElement("a");
  a.download = "sintu-photo.png";
  a.href = $("canvas").toDataURL("image/png");
  a.click();
};
handle(load)();
