"use strict";

const $ = id => document.getElementById(id);
const show = (el, visible = true) => { el.hidden = !visible; };
const svg = name => {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("aria-hidden", "true");
  const u = document.createElementNS("http://www.w3.org/2000/svg", "use");
  u.setAttribute("href", "#i-" + name);
  s.append(u);
  return s;
};
const node = (tag, cls, value) => {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (value !== undefined) el.textContent = value;
  return el;
};
const btn = (label, cls, icon) => {
  const b = node("button", cls);
  b.type = "button";
  if (icon) b.append(svg(icon));
  if (label) b.append(document.createTextNode(label));
  return b;
};
const url = (path, params = {}) => {
  const search = new URLSearchParams();
  for (const [key, val] of Object.entries(params)) if (val !== undefined && val !== null) search.set(key, val);
  return path + (search.size ? "?" + search.toString() : "");
};
class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}
const errorText = (payload, status) => {
  const d = payload?.detail;
  if (typeof d === "string" && d) return d;
  if (Array.isArray(d)) return d.map(e => e?.msg || "Проверьте введённые данные").join("; ");
  return ({
    401: "Необходимо войти в аккаунт.",
    403: "Действие недоступно.",
    404: "Объект не найден.",
    409: "Объект с таким именем уже существует.",
    413: "Размер запроса превышает допустимый.",
    422: "Проверьте введённые данные.",
    507: "Недостаточно места в хранилище."
  })[status] || "Не удалось выполнить операцию. Попробуйте ещё раз.";
};
const state = { user:null, path:"/", items:[], view:"list", auth:"login", section:"drive", dialog:null, menuTrigger:null, shareFiles:[], shareId:null, version:0, request:0 };
let uploadBusy = false, sharingBusy = false, dialogBusy = false, logoutBusy = false;
let logoutBackdropPointer = false;
async function api(path, options = {}) {
  const { ignore401 = false, ...init } = options;
  const version = state.version;
  let response;
  try { response = await fetch(path, { ...init, credentials:"same-origin", cache:"no-store" }); }
  catch { throw new ApiError(0, "Нет соединения с сервером. Проверьте подключение."); }
  let payload = null;
  try { payload = await response.json(); } catch {}
  if (!response.ok) {
    if (response.status === 401 && !ignore401 && version === state.version) expire();
    throw new ApiError(response.status, errorText(payload, response.status));
  }
  return payload;
}
function json(body) { return {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)}; }
function message(id, text) { const el = $(id); el.textContent = text || ""; show(el, Boolean(text)); }
function toast(text, error = false) {
  const container = $("toasts");
  while (container.children.length >= 3) container.firstElementChild.remove();
  const t = node("div", "toast" + (error ? " error" : ""));
  t.append(svg(error ? "close" : "check"), node("span", "", text)); container.append(t);
  setTimeout(() => t.remove(), 4500);
}
function formatBytes(n) {
  if (n === null || n === undefined || !Number.isFinite(Number(n))) return "—";
  let amount = Number(n), i = 0;
  const units = ["Б", "КБ", "МБ", "ГБ", "ТБ"];
  while (Math.abs(amount) >= 1024 && i < units.length - 1) { amount /= 1024; i++; }
  return new Intl.NumberFormat("ru-RU", {maximumFractionDigits:i ? 1 : 0}).format(amount) + " " + units[i];
}
const shareModes = {
  "10m": {label:"10 минут", detail:"Ссылка действует 10 минут. Получатель может скачивать файлы повторно до истечения срока."},
  "1h": {label:"1 час", detail:"Ссылка действует 1 час. Получатель может скачивать файлы повторно до истечения срока."},
  "5h": {label:"5 часов", detail:"Ссылка действует 5 часов. Получатель может скачивать файлы повторно до истечения срока."},
  "24h": {label:"24 часа", detail:"Ссылка действует 24 часа. Получатель может скачивать файлы повторно до истечения срока."},
  "once": {label:"Одноразовая", detail:"Ссылка ждёт скачивания до 3 часов. После завершения передачи сервером копия удаляется, а исходные файлы остаются. Простое открытие ссылки не расходует её."}
};
function selectedShareMode() {
  const mode = document.querySelector('input[name="share-lifetime"]:checked')?.value;
  return Object.hasOwn(shareModes, mode) ? mode : "24h";
}
function updateShareMode() {
  const mode = selectedShareMode();
  $("share-mode-note").textContent = shareModes[mode].detail;
  $("share-mode-note").classList.toggle("once-note", mode === "once");
}
function clearShareResult() {
  state.shareId = null;
  $("share-url").value = "";
  $("copy-link").disabled = false;
  $("share-mode-badge").textContent = "";
  $("share-mode-badge").classList.remove("once-badge");
  $("share-expiry").textContent = "";
  $("share-result-note").textContent = "";
  show($("share-result"), false);
}
function resetShare() {
  state.shareFiles = []; clearShareResult();
  $("share-files").replaceChildren();
  $("revoke-url").value = "";
  $("share-lifetime").querySelector('input[value="24h"]').checked = true;
  updateShareMode();
  $("share-upload").disabled = true;
  show($("share-result"), false);
  message("share-error", "");
}
function showAuth() {
  state.version++; state.request++; state.user = null; state.path = "/"; state.items = [];
  updateSummary(null);
  $("files-list").replaceChildren(); $("breadcrumbs").replaceChildren(); $("search").value = "";
  $("profile-name").textContent = "—"; $("profile-email").textContent = ""; $("avatar").textContent = "—";
  $("quota-text").textContent = "—"; $("quota-free").textContent = "";
  $("quota-bar").style.width = "0%";
  $("password").value = ""; $("email").value = ""; $("username").value = "";
  resetShare(); closeMenu(); closeNav(); if ($("action-dialog").open) $("action-dialog").close();
  if ($("logout-dialog").open) $("logout-dialog").close();
  state.dialog = null;
  $("dialog-title").textContent = ""; $("dialog-note").textContent = ""; $("dialog-input").value = "";
  $("item-menu").replaceChildren(); $("toasts").replaceChildren();
  $("upload-input").value = ""; $("share-input").value = "";
  ["drive-error","dialog-error","logout-error"].forEach(id=>message(id,""));
  ["upload-status","share-progress"].forEach(id=>show($(id),false));
  show($("workspace"), false); show($("startup"), false); show($("auth")); authMode("login");
}
function expire() {
  if (!state.user && !$("auth").hidden) return;
  showAuth(); toast("Сессия завершена. Войдите снова.", true);
}
function authMode(mode) {
  state.auth = mode; const signup = mode === "registration";
  $("login-tab").classList.toggle("active", !signup); $("register-tab").classList.toggle("active", signup);
  $("login-tab").setAttribute("aria-pressed", String(!signup)); $("register-tab").setAttribute("aria-pressed", String(signup));
  $("email").disabled = !signup; $("email").required = signup; show($("email-field"), signup);
  $("password").autocomplete = signup ? "new-password" : "current-password";
  $("auth-title").textContent = signup ? "Создайте аккаунт" : "С возвращением";
  $("auth-subtitle").textContent = signup ? "Откройте своё личное пространство для файлов." : "Войдите, чтобы продолжить работу с файлами.";
  $("auth-submit").replaceChildren(document.createTextNode(signup ? "Создать аккаунт" : "Войти"), svg("chevron"));
  message("auth-error", "");
}
async function authenticate(event) {
  event.preventDefault(); const submit = $("auth-submit");
  submit.disabled = true; $("login-tab").disabled = true; $("register-tab").disabled = true;
  message("auth-error", "");
  const body = {username:$("username").value.trim(), password:$("password").value};
  if (state.auth === "registration") body.email = $("email").value.trim();
  try {
    await api("/users/" + state.auth, {...json(body), ignore401:true});
    const user = await api("/users/me", {ignore401:true});
    enter(user);
  } catch (e) { message("auth-error", e.message); }
  finally { $("password").value = ""; submit.disabled = false; $("login-tab").disabled = false; $("register-tab").disabled = false; }
}
function updateQuota(data) {
  const used = Number(data?.used_bytes), limit = Number(data?.limit_bytes);
  if (!Number.isFinite(used) || !Number.isFinite(limit) || limit < 0) return;
  const percent = limit ? Math.max(0,Math.min(100, used/limit*100)) : 0;
  $("quota-text").textContent = formatBytes(used) + " / " + formatBytes(limit);
  $("quota-free").textContent = "Свободно " + formatBytes(data.available_bytes ?? Math.max(0, limit-used));
  $("quota-bar").style.width = percent + "%";
  $("quota-bar").parentElement.setAttribute("aria-valuenow", String(Math.round(percent)));
}
async function quota() {
  const version = state.version;
  try { const data = await api("/catalogs/quota"); if (version === state.version) updateQuota(data); }
  catch { if (state.user) $("quota-free").textContent = "Не удалось обновить место"; }
}
function enter(user) {
  state.version++; state.user = user; state.path = "/"; $("profile-name").textContent = user.username || "Пользователь";
  $("profile-email").textContent = user.email || ""; $("avatar").textContent = (user.username || "П").trim()[0]?.toUpperCase() || "П";
  updateQuota(user); show($("auth"), false); show($("startup"), false); show($("workspace"));
  section("drive"); load("/"); quota();
}
function openLogoutDialog() {
  if (!state.user || logoutBusy || $("logout-dialog").open) return;
  closeMenu();
  logoutBackdropPointer = false;
  message("logout-error", "");
  $("logout-dialog").showModal();
  $("logout-cancel").focus();
}
function cancelLogoutDialog() {
  if (!logoutBusy && $("logout-dialog").open) $("logout-dialog").close();
}
function outsideLogoutDialog(event) {
  const box = $("logout-dialog").getBoundingClientRect();
  return event.target === $("logout-dialog") &&
    (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom);
}
async function logout() {
  if (logoutBusy || !state.user || !$("logout-dialog").open) return;
  logoutBusy = true;
  const version = state.version;
  $("logout").disabled = true;
  $("logout-confirm").disabled = true;
  $("logout-cancel").disabled = true;
  $("logout-confirm").textContent = "Выходим…";
  $("logout-dialog").setAttribute("aria-busy", "true");
  message("logout-error", "");
  try {
    await api("/users/logout", {method:"POST", ignore401:true});
    if (version === state.version) showAuth();
  } catch (e) {
    if (version === state.version) {
      if (e.status === 401) showAuth();
      else message("logout-error", "Не удалось выйти: " + e.message);
    }
  } finally {
    logoutBusy = false;
    $("logout").disabled = false;
    $("logout-confirm").disabled = false;
    $("logout-cancel").disabled = false;
    $("logout-confirm").textContent = "Выйти";
    $("logout-dialog").removeAttribute("aria-busy");
    if (version === state.version && $("logout-dialog").open) $("logout-cancel").focus();
  }
}
function closeNav() { $("sidebar").classList.remove("open"); show($("nav-mask"), false); }
function section(name) {
  state.section = name;
  show($("drive-view"), name === "drive"); show($("share-view"), name === "share");
  $("nav-drive").classList.toggle("active", name === "drive"); $("nav-share").classList.toggle("active", name === "share");
  $("section-title").textContent = name === "drive" ? "Мои файлы" : "Передача файлов";
  closeMenu(); closeNav();
}
const join = (path, name) => path === "/" ? name : path + "/" + name;
function breadcrumbs() {
  const el = $("breadcrumbs"); el.replaceChildren();
  const home = btn("Мои файлы", "", "drive"); home.addEventListener("click", () => load("/")); el.append(home);
  const parts = state.path === "/" ? [] : state.path.split("/");
  parts.forEach((name, i) => {
    el.append(svg("chevron"));
    const b = btn(name, ""); b.addEventListener("click", () => load(parts.slice(0,i+1).join("/"))); el.append(b);
  });
  el.lastElementChild?.setAttribute("aria-current", "page");
}
async function load(path = state.path, preserveSearch = false) {
  if (!state.user) return;
  closeMenu(); const request = ++state.request; const version = state.version;
  show($("loading")); show($("empty"), false); show($("files-list"), false); message("drive-error", "");
  $("list-count").textContent = "Загрузка…";
  updateSummary(null);
  try {
    const data = await api(url("/catalogs/get", {path}), {method:"POST"});
    if (request !== state.request || version !== state.version) return;
    if (!Array.isArray(data?.items)) throw new Error("Сервер не вернул список объектов.");
    state.path = path;
    state.items = data.items.filter(i => i && typeof i.name === "string" && ["file","directory"].includes(i.type));
    if (!preserveSearch) $("search").value = "";
    updateSummary(state.items);
    breadcrumbs(); render();
  } catch (e) {
    if (request === state.request && version === state.version) {
      message("drive-error", e.message);
      $("list-count").textContent = "Не удалось обновить список";
      breadcrumbs();
    }
  } finally { if (request === state.request && version === state.version) show($("loading"), false); }
}
function updateSummary(items) {
  if (!items) {
    ["summary-folders", "summary-files", "summary-size"].forEach(id => { $(id).textContent = "—"; });
    return;
  }
  const files = items.filter(item => item.type === "file");
  const folders = items.length - files.length;
  const knownSizes = files.every(item => Number.isFinite(Number(item.size_bytes)) && item.size_bytes != null);
  const bytes = files.reduce((total, item) => total + Number(item.size_bytes || 0), 0);
  $("summary-folders").textContent = new Intl.NumberFormat("ru-RU").format(folders);
  $("summary-files").textContent = new Intl.NumberFormat("ru-RU").format(files.length);
  $("summary-size").textContent = knownSizes ? formatBytes(bytes) : "—";
}
function fileKind(item) {
  if (item.type === "directory") return ["folder","Папка"];
  const ext = item.name.toLowerCase().split(".").pop();
  if (["jpg","jpeg","png","gif","webp","heic","bmp","avif","svg"].includes(ext)) return ["image","Изображение"];
  if (["mp4","mov","avi","mkv","webm","m4v"].includes(ext)) return ["video","Видео"];
  if (["mp3","wav","aac","flac","ogg","m4a"].includes(ext)) return ["music","Аудио"];
  if (["zip","rar","7z","gz","tar","bz2"].includes(ext)) return ["archive","Архив"];
  return ["file", ext !== item.name.toLowerCase() && /^[a-z0-9]{1,6}$/.test(ext) ? ext.toUpperCase() : "Файл"];
}
const collator = new Intl.Collator("ru", {numeric:true,sensitivity:"base"});
function visibleItems() {
  const search = $("search").value.trim().toLocaleLowerCase("ru");
  const mode = $("sort").value;
  return state.items.filter(i=>i.name.toLocaleLowerCase("ru").includes(search)).sort((a,b)=>{
    if (a.type !== b.type) return a.type === "directory" ? -1 : 1;
    const nameCompare = collator.compare(a.name,b.name);
    if (mode === "name-desc") return -nameCompare;
    if (mode.startsWith("size") && a.type !== "directory") {
      const n = Number(a.size_bytes || 0)-Number(b.size_bytes || 0);
      if (n) return mode === "size-desc" ? -n : n;
    }
    return nameCompare;
  });
}
function itemPath(item) { return join(state.path,item.name); }
function openItem(item) {
  if (item.type === "directory") load(itemPath(item));
  else download(item);
}
async function download(item) {
  if (item.id === undefined || item.id === null) return toast("У файла нет идентификатора.",true);
  // A normal same-origin navigation streams attachments without buffering them in JS.
  const href = url("/catalogs/download", {file_id:item.id}), version = state.version;
  try {
    await api(href, {method:"HEAD"});
    if(version!==state.version)return;
    const link = node("a"); link.href = href; link.download = ""; link.hidden = true;
    document.body.append(link); link.click(); link.remove();
  } catch(e) { if(version===state.version)toast(e.message,true); }
}
function render() {
  const list = $("files-list"); list.replaceChildren(); closeMenu();
  const items = visibleItems(), files = state.items.length, found = items.length, search = $("search").value.trim();
  show($("empty"), !found); show(list, Boolean(found));
  $("empty").classList.toggle("search-empty", Boolean(search));
  $("empty-title").textContent = search ? "Ничего не найдено" : "Здесь пока пусто";
  $("empty-note").textContent = search ? "Попробуйте изменить поисковый запрос." : "Загрузите файлы или создайте папку. Можно перетащить файлы прямо сюда.";
  show($("empty-upload"), !search);
  $("list-count").textContent = search ? "Найдено: " + found + " из " + files : "Объектов: " + files;
  if (!found) return;
  list.className = state.view === "grid" ? "files-grid" : "";
  if (state.view === "list") {
    const header = node("div","file-header");
    header.append(node("span","","Название"),node("span","file-type","Тип"),node("span","","Размер"),node("span","",""));
    list.append(header);
  }
  for(const item of items) {
    const [kind, type] = fileKind(item), size = item.type === "directory" ? "—" : formatBytes(item.size_bytes);
    const row = node("div",(state.view === "grid" ? "file-card" : "file-row") + " kind-" + kind);
    const name = btn("", "file-name"), icon = node("span","file-icon " + kind);
    icon.append(svg(kind)); name.append(icon,node("span","",item.name)); name.title = item.name;
    name.addEventListener("click",()=>openItem(item));
    const menu = btn("", "icon-button file-menu","more");
    menu.setAttribute("aria-label","Действия: " + item.name); menu.setAttribute("aria-haspopup","menu");
    menu.setAttribute("aria-expanded","false"); menu.addEventListener("click",e=>openMenu(e,item,menu));
    row.append(name);
    if (state.view === "grid") {
      const meta = node("div","card-meta"); meta.append(node("span","",type),node("span","",item.type === "directory" ? "" : size)); row.append(meta);
    } else row.append(node("span","file-type",type),node("span","file-size",size));
    row.append(menu); list.append(row);
  }
}
function setView(view) {
  state.view = view;
  $("list-view").classList.toggle("active",view==="list"); $("grid-view").classList.toggle("active",view==="grid");
  $("list-view").setAttribute("aria-pressed",String(view==="list"));$("grid-view").setAttribute("aria-pressed",String(view==="grid"));
  if ($("loading").hidden) render();
}
function closeMenu(focus = false) {
  show($("item-menu"),false);
  if (state.menuTrigger) { state.menuTrigger.setAttribute("aria-expanded","false"); if(focus) state.menuTrigger.focus(); state.menuTrigger=null; }
}
function openMenu(event,item,trigger) {
  event.stopPropagation(); if (state.menuTrigger === trigger) return closeMenu();
  closeMenu(); const menu = $("item-menu"); menu.replaceChildren();
  const actions = [
    [item.type==="file"?"Скачать":"Открыть",item.type==="file"?"download":"folder",()=>openItem(item)],
    ["Переименовать","edit",()=>openDialog("rename",item)],
    ["Переместить","move",()=>openDialog("move",item)],
    ["Удалить","trash",()=>openDialog("delete",item)]
  ];
  for (const [name,icon,action] of actions) {
    const b=btn(name, icon==="trash"?"delete":"",icon);b.setAttribute("role","menuitem");
    b.addEventListener("click",()=>{closeMenu();action();});menu.append(b);
  }
  show(menu); state.menuTrigger=trigger;trigger.setAttribute("aria-expanded","true");
  const r=trigger.getBoundingClientRect(), m=menu.getBoundingClientRect();
  menu.style.left=Math.max(8,Math.min(window.innerWidth-m.width-8,r.right-m.width))+"px";
  menu.style.top=Math.max(8,r.bottom+m.height<window.innerHeight-8?r.bottom+3:r.top-m.height-3)+"px";
  menu.querySelector("button")?.focus();
}
function openDialog(kind,item=null) {
  state.dialog={kind,item,path:state.path};const d=$("action-dialog"), i=$("dialog-input"), submit=$("dialog-submit");
  message("dialog-error",""); show($("dialog-input-wrap"),kind!=="delete"); i.required=kind!=="delete"; i.disabled=kind==="delete";
  submit.className="button "+(kind==="delete"?"danger":"primary");
  const name=item?.name || "";
  const opts={
    mkdir:["Новая папка","Введите название новой папки.","Название","Создать",""],
    rename:["Переименовать","Новое имя для «"+name+"».","Новое имя","Сохранить",name],
    move:["Переместить","Укажите путь существующей папки от корня. Например: Документы/Проекты. Для корневой папки введите /.","Путь назначения","Переместить","/"],
    delete:["Удалить объект","Удалить «"+name+"»? Действие невозможно отменить.","","Удалить",""]
  }[kind];
  $("dialog-title").textContent=opts[0];$("dialog-note").textContent=opts[1]; $("dialog-label").textContent=opts[2];submit.textContent=opts[3];i.value=opts[4];
  d.showModal(); if(kind==="delete") $("dialog-cancel").focus(); else {i.focus();i.select();}
}
function closeDialog(){if(!dialogBusy && $("action-dialog").open) $("action-dialog").close();}
function validName(n){return n.length>0&&n!=="."&&n!==".."&&!/[\/\\\u0000-\u001f]/.test(n);}
async function dialogSubmit(event) {
  event.preventDefault(); if(dialogBusy || !state.dialog)return;
  const {kind,item,path}=state.dialog;const value=$("dialog-input").value.trim();
  const resource=item?join(path,item.name):null, file_id=item?.type==="file"?item.id:undefined;
  let endpoint, params;
  if(kind==="mkdir" || kind==="rename"){
    if(!validName(value))return message("dialog-error","Введите корректное имя без разделителей / и \\.");
  }
  if(kind==="mkdir"){endpoint="/catalogs/mkdir";params={path:join(path,value)};}
  if(kind==="rename"){endpoint="/catalogs/rename";params={path:resource,name:value,file_id};}
  if(kind==="delete"){endpoint="/catalogs/delete";params={path:resource,file_id};}
  if(kind==="move"){
    if(value!=="/" && !value.split("/").every(validName))return message("dialog-error","Укажите корректный относительный путь или /.");
    endpoint="/catalogs/move";params={path:resource,destination:value,file_id};
  }
  dialogBusy=true; $("dialog-submit").disabled=true; $("dialog-cancel").disabled=true; $("cancel-dialog").disabled=true; message("dialog-error","");
  try {
    await api(url(endpoint,params),{method:"POST"});
    if(state.user){
      $("action-dialog").close();
      toast(({mkdir:"Папка создана",rename:"Имя изменено",delete:"Объект удалён",move:"Объект перемещён"})[kind]);
      load(state.path,true); quota();
    }
  } catch(e){if($("action-dialog").open) message("dialog-error",e.message);}
  finally{dialogBusy=false;$("dialog-submit").disabled=false;$("dialog-cancel").disabled=false;$("cancel-dialog").disabled=false;}
}
function uploadRequest(endpoint, files, progressElement) {
  const form=new FormData();for(const f of files)form.append("ufiles",f,f.name);
  show(progressElement); const progress=progressElement.querySelector("progress"), label=progressElement.querySelector(".upload-label");
  progress.removeAttribute("value");label.textContent="Загружаем файлы…";
  return new Promise((resolve,reject)=>{
    const xhr=new XMLHttpRequest(); const version=state.version; xhr.open("POST",endpoint);
    xhr.upload.onprogress=e=>{
      if(e.lengthComputable){const p=Math.min(100,Math.round(e.loaded/e.total*100));progress.value=p;label.textContent=p===100?"Сервер сохраняет файлы…":"Загрузка: "+p+"%";}
    };
    xhr.onload=()=>{
      let result=null;try{result=JSON.parse(xhr.responseText);}catch{}
      if(xhr.status>=200&&xhr.status<300)resolve(result);
      else {if(xhr.status===401&&version===state.version)expire();reject(new ApiError(xhr.status,errorText(result,xhr.status)));}
    };
    xhr.onerror=()=>reject(new ApiError(0,"Нет соединения с сервером."));
    xhr.onabort=()=>reject(new ApiError(0,"Загрузка прервана."));
    xhr.send(form);
  }).finally(()=>show(progressElement,false));
}
async function uploadFiles(files) {
  files=Array.from(files);if(!files.length||uploadBusy||!state.user)return;
  uploadBusy=true;$("upload").disabled=true;$("empty-upload").disabled=true;
  const path=state.path, version=state.version;
  message("drive-error","");
  try{
    await uploadRequest(url("/catalogs/upload",{path}),files,$("upload-status"));
    if(version===state.version){toast("Загрузка завершена: "+files.length);load(state.path,true);quota();}
  }catch(e){if(version===state.version){message("drive-error",e.message);toast(e.message,true);}}
  finally{uploadBusy=false;$("upload").disabled=false;$("empty-upload").disabled=false;$("upload-input").value="";}
}
function selectShare(files) {
  if(sharingBusy)return;
  state.shareFiles=Array.from(files);clearShareResult();
  const list=$("share-files");list.replaceChildren();message("share-error","");
  for(const file of state.shareFiles){const li=node("li");li.append(svg("file"),node("span","",file.name),node("small","",formatBytes(file.size)));list.append(li);}
  $("share-upload").disabled=!state.shareFiles.length;
}
async function publishShare(){
  if(sharingBusy||!state.shareFiles.length||!state.user)return;
  const mode = selectedShareMode();
  sharingBusy=true;$("share-upload").disabled=true;$("share-select").disabled=true;$("share-input").disabled=true;
  $("share-lifetime").disabled=true;
  $("share-upload").textContent="Создаём ссылку…";
  message("share-error","");const version=state.version;
  try{
    const result=await uploadRequest(url("/sharing/upload", {lifetime:mode}),state.shareFiles,$("share-progress"));
    if(version!==state.version)return;
    const id=result?.id;
    if(typeof id!=="string"||!/^[a-zA-Z0-9_-]+$/.test(id))throw new Error("Сервер не вернул корректную ссылку.");
    state.shareId=id;
    $("share-url").value=location.origin+"/sharing/download/"+encodeURIComponent(id);
    const actualMode = Object.hasOwn(shareModes, result.lifetime) ? result.lifetime : null;
    const confirmedMode = actualMode === mode && result.one_time === (mode === "once");
    const oneTime = confirmedMode && actualMode === "once";
    const expiry = new Date(Number(result.expires_at) * 1000);
    const validExpiry = !Number.isNaN(expiry.getTime()) && expiry.getTime() > 0;
    $("share-mode-badge").textContent = confirmedMode ? shareModes[actualMode].label : "Режим не подтверждён";
    $("share-mode-badge").classList.toggle("once-badge", oneTime);
    $("share-expiry").textContent = validExpiry ?
      (oneTime ? "Скачать можно до " : "Действует до ") + new Intl.DateTimeFormat("ru-RU",{dateStyle:"medium",timeStyle:"short"}).format(expiry) + "." :
      confirmedMode ? "Срок ссылки: " + (oneTime ? "одноразовая, до 3 часов в ожидании" : shareModes[actualMode].label) + "." : "Срок не подтверждён сервером.";
    $("share-result-note").textContent = !confirmedMode ?
      "Сервер не подтвердил выбранный режим. Не передавайте ссылку до проверки; её можно отозвать ниже." :
      oneTime ? "Скачивание возможно один раз. После завершения передачи сервером копия удалится. Исходные файлы останутся." :
      "Любой, у кого есть ссылка, сможет скачать файлы до истечения срока.";
    $("copy-link").disabled = !confirmedMode || !validExpiry;
    show($("share-result"));state.shareFiles=[];$("share-files").replaceChildren();
    $("share-result").scrollIntoView({block:"nearest", behavior:"auto"});
    toast(confirmedMode ? "Ссылка создана" : "Режим ссылки не подтверждён", !confirmedMode);
    quota();
  }catch(e){if(version===state.version)message("share-error",e.message);}
  finally{sharingBusy=false;$("share-upload").disabled=!state.shareFiles.length;$("share-upload").textContent="Создать ссылку";$("share-select").disabled=false;$("share-input").disabled=false;$("share-input").value="";$("share-lifetime").disabled=false;}
}
async function copyLink(){
  const link=$("share-url");
  try{await navigator.clipboard.writeText(link.value);toast("Ссылка скопирована");}
  catch{link.focus();link.select();toast("Скопируйте выделенную ссылку вручную.");}
}
async function revokeLink(id=state.shareId){
  if(!id)return;
  const version=state.version;
  $("revoke-link").disabled=true;$("revoke-old").disabled=true;
  message("share-error","");
  try{
    await api("/sharing/"+encodeURIComponent(id),{method:"DELETE"});
    if(version!==state.version)return;
    if(id===state.shareId)clearShareResult();
    $("revoke-url").value="";
    toast("Ссылка отозвана");quota();
  }
  catch(e){if(version===state.version)message("share-error",e.message);}
  finally{$("revoke-link").disabled=false;$("revoke-old").disabled=false;}
}
function revokeOld(){
  try{
    const parsed=new URL($("revoke-url").value.trim());
    const match=parsed.pathname.match(/^\/sharing\/download\/([A-Za-z0-9_-]+)$/);
    if(parsed.origin!==location.origin||!match||parsed.search||parsed.hash||parsed.username||parsed.password)throw Error();
    revokeLink(match[1]);
  }catch{message("share-error","Вставьте полную ссылку, созданную в этом облаке.");}
}
function transferDrop(el,handler,classTarget){
  let depth=0;
  el.addEventListener("dragenter",e=>{if(!e.dataTransfer.types.includes("Files"))return;e.preventDefault();depth++;classTarget(true);});
  el.addEventListener("dragover",e=>{if(!e.dataTransfer.types.includes("Files"))return;e.preventDefault();e.dataTransfer.dropEffect="copy";});
  el.addEventListener("dragleave",e=>{e.preventDefault();depth=Math.max(0,depth-1);if(depth===0)classTarget(false);});
  el.addEventListener("drop",e=>{if(!e.dataTransfer.types.includes("Files"))return;e.preventDefault();depth=0;classTarget(false);handler(e.dataTransfer.files);});
}
$("login-tab").addEventListener("click",()=>authMode("login"));$("register-tab").addEventListener("click",()=>authMode("registration"));
$("auth-form").addEventListener("submit",authenticate);$("logout").addEventListener("click",openLogoutDialog);
$("logout-confirm").addEventListener("click",logout);
$("logout-cancel").addEventListener("click",cancelLogoutDialog);
$("logout-dialog").addEventListener("cancel",e=>{e.preventDefault();cancelLogoutDialog();});
$("logout-dialog").addEventListener("close",()=>{
  logoutBackdropPointer = false;
  if (state.user && !$("logout-dialog").open && !$("workspace").hidden) $("logout").focus();
});
$("logout-dialog").addEventListener("pointerdown",e=>{logoutBackdropPointer=outsideLogoutDialog(e);});
$("logout-dialog").addEventListener("pointercancel",()=>{logoutBackdropPointer=false;});
$("logout-dialog").addEventListener("click",e=>{
  if(logoutBackdropPointer && outsideLogoutDialog(e))cancelLogoutDialog();
  logoutBackdropPointer=false;
});
$("nav-drive").addEventListener("click",()=>section("drive"));$("nav-share").addEventListener("click",()=>section("share"));
$("mobile-nav").addEventListener("click",()=>{$("sidebar").classList.add("open");show($("nav-mask"));});$("nav-mask").addEventListener("click",closeNav);
$("refresh").addEventListener("click",()=>{load(state.path,true);quota();});$("search").addEventListener("input",()=>{if($("loading").hidden)render();});$("sort").addEventListener("change",()=>{if($("loading").hidden)render();});
$("list-view").addEventListener("click",()=>setView("list"));$("grid-view").addEventListener("click",()=>setView("grid"));
$("mkdir").addEventListener("click",()=>openDialog("mkdir"));$("upload").addEventListener("click",()=>$("upload-input").click());$("empty-upload").addEventListener("click",()=>$("upload-input").click());
$("upload-input").addEventListener("change",e=>uploadFiles(e.target.files));transferDrop($("drop-zone"),uploadFiles,v=>show($("drop-overlay"),v));
$("share-select").addEventListener("click",()=>$("share-input").click());$("share-input").addEventListener("change",e=>selectShare(e.target.files));
transferDrop($("share-drop"),selectShare,v=>$("share-drop").classList.toggle("dragging",v));
$("share-lifetime").addEventListener("change",updateShareMode);
$("share-upload").addEventListener("click",publishShare);$("copy-link").addEventListener("click",copyLink);$("revoke-link").addEventListener("click",()=>revokeLink());$("revoke-old").addEventListener("click",revokeOld);
$("cancel-dialog").addEventListener("click",closeDialog);$("dialog-cancel").addEventListener("click",closeDialog);$("action-form").addEventListener("submit",dialogSubmit);
$("action-dialog").addEventListener("cancel",e=>{if(dialogBusy)e.preventDefault();});
document.addEventListener("click",e=>{if(!$("item-menu").contains(e.target))closeMenu();});
document.addEventListener("keydown",e=>{
  if($("logout-dialog").open)return;
  if(e.key==="Escape"){closeMenu(true);closeNav();}
  const menu=$("item-menu");if(!menu.hidden&&["ArrowDown","ArrowUp"].includes(e.key)){e.preventDefault();const links=Array.from(menu.querySelectorAll("button"));let idx=links.indexOf(document.activeElement);idx=(idx+(e.key==="ArrowDown"?1:-1)+links.length)%links.length;links[idx]?.focus();}
});
window.addEventListener("pageshow",async event=>{
  if(!event.persisted || !state.user)return;
  const version=state.version;
  try {
    const user=await api("/users/me");
    if(version===state.version){
      if(user.username!==state.user.username || user.email!==state.user.email)enter(user);
      else {load(state.path,true);quota();}
    }
  } catch(e){if(version===state.version&&e.status!==401)toast(e.message,true);}
});
window.addEventListener("resize",()=>closeMenu());window.addEventListener("scroll",()=>closeMenu(),true);
(async function start(){
  try{enter(await api("/users/me",{ignore401:true}));}
  catch(e){showAuth();if(e.status!==401)message("auth-error",e.message);}
})();
