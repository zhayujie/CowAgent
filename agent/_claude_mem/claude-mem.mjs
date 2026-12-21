import{existsSync as IE}from"node:fs";import{isAbsolute as LE}from"node:path";import{lstatSync as uc,mkdirSync as SE,realpathSync as AE}from"node:fs";import{join as RE}from"node:path";import{DatabaseSync as fc}from"node:sqlite";class le extends fc{get inTransaction(){return this.isTransaction}prepare(e){let t=super.prepare(e);return t.finalize=t.close,t.safeIntegers=(r=!0)=>(t.setReadBigInts(r),t),t.values=(...r)=>{t.setReturnArrays(!0);try{return t.all(...r)}finally{t.setReturnArrays(!1)}},t}query(e){return this.prepare(e)}run(e,t){if(t===void 0)return this.exec(e);let r=this.prepare(e);try{return r.run(...t)}finally{r.close()}}transaction(e){let t=(n,s)=>{let o=this.isTransaction;this.exec(o?"SAVEPOINT cmem":n);try{let i=e(...s);return this.exec(o?"RELEASE cmem":"COMMIT"),i}catch(i){if(this.isTransaction)this.exec(o?"ROLLBACK TO cmem; RELEASE cmem":"ROLLBACK");throw i}},r=(...n)=>t("BEGIN",n);return r.immediate=(...n)=>t("BEGIN IMMEDIATE",n),r}}import{createHash as NE}from"node:crypto";var hc=new Set,Tc=0;function _e(e,t,r="additive",n){Tc++;for(let s of hc)s({scope:e,reason:t,kind:r,...n?{changes:n}:{}})}import{createHash as tc,randomUUID as rc}from"crypto";import{join as x,dirname as jc,basename as Wc}from"path";import{homedir as Gc}from"os";import{mkdirSync as zc,chmodSync as Xc}from"fs";import{fileURLToPath as Kc}from"url";import{existsSync as Bc}from"fs";import{homedir as Hc}from"os";import{join as Yn}from"path";import{closeSync as _r,existsSync as Ac,fchmodSync as Rc,fsyncSync as Wn,lstatSync as Nc,mkdirSync as Oc,openSync as Er,readFileSync as bc,readlinkSync as Ic,realpathSync as zn,renameSync as Lc,statSync as Cc,unlinkSync as yc,writeSync as Dc}from"fs";import{randomBytes as vc}from"crypto";import{basename as Xn,dirname as Lt,join as Kn,resolve as pr}from"path";var gc=null;function Sc(e){return(gc??process.stderr.write.bind(process.stderr))(e)}function De(e){Sc(e)}var UE=Promise.resolve(!1);var mr=process.platform==="win32";function Ke(e){return e.replace(/^\uFEFF/,"")}function fr(e){return JSON.parse(Ke(e))}function Ve(e){return fr(bc(e,"utf-8"))}function Mc(e){if(!Ac(e))Oc(e,{recursive:!0})}function Vn(e){try{return zn(e)}catch(t){if(t.code!=="ENOENT")throw t;let r=Lt(e);if(r===e)return e;return Kn(Vn(r),Xn(e))}}function Uc(e){let t=e,r=new Set;try{while(Nc(t).isSymbolicLink()){let n=pr(t);if(r.has(n))throw Object.assign(Error(`Symlink loop at ${t}`),{code:"ELOOP"});r.add(n);try{return zn(t)}catch(s){if(s.code!=="ENOENT")throw s;let o=s instanceof Error?s:Error(String(s));De(`claude-mem: realpathSync failed for ${t}, resolving symlink manually: ${o.message}
`);let i=Ic(t);t=pr(Vn(Lt(pr(t))),i)}}}catch(n){if(n.code!=="ENOENT")throw n}return t}var wc=new Set(["EPERM","EBUSY","EACCES"]),Gn=[10,20,40,80,160,320];function xc(e){Atomics.wait(new Int32Array(new SharedArrayBuffer(4)),0,0,e)}function kc(e,t,r=Lc,n=mr){if(!n)return r(e,t);for(let s=0;;s++)try{r(e,t);return}catch(o){let i=o.code??"";if(s>=Gn.length||!wc.has(i))throw o;xc(Gn[s])}}function Pc(e,t,r={}){let n=Uc(e);Mc(Lt(n));let s=Lt(n),o=Xn(n),i=Kn(s,`.${o}.${process.pid}.${vc(6).toString("hex")}.tmp`),c=r.mode;if(c===void 0)try{c=Cc(n).mode&511}catch{}let a;try{if(a=c!==void 0?Er(i,"wx",c):Er(i,"wx"),c!==void 0&&!mr)Rc(a,c);let d=0;while(d<t.length){let u=Dc(a,t,d,t.length-d);if(u===0)throw Error(`writeSync stalled at ${d}/${t.length} bytes`);d+=u}if(Wn(a),_r(a),a=void 0,kc(i,n),!mr){let u;try{u=Er(s,"r"),Wn(u)}catch(l){let E=l instanceof Error?l:Error(String(l));De(`claude-mem: directory fsync failed for ${s}: ${E.message}
`)}finally{if(u!==void 0)try{_r(u)}catch{}}}}catch(d){if(a!==void 0)try{_r(a)}catch{}try{yc(i)}catch{}throw d}}function Z(e,t,r={}){Pc(e,Buffer.from(JSON.stringify(t,null,2)+`
`,"utf-8"),r)}import{homedir as $c}from"os";import{join as Fc}from"path";function J(e,t=process.platform,r=$c()){if(typeof e!=="string"||e.length===0)return e;if(e==="~")return r;if(e.startsWith("~/")||t==="win32"&&e.startsWith("~\\"))return Fc(r,e.slice(2));return e}var Zn=(e)=>e!==null&&typeof e==="object"&&!Array.isArray(e);function hr(e){let t=e.env;return Zn(t)&&Object.keys(t).some((r)=>r.startsWith("CLAUDE_MEM_"))?"nested":"flat"}function Ne(e){return hr(e)==="nested"?e.env:e}function qn(e){if(hr(e)!=="nested")return e;return Object.fromEntries(Object.entries(e).filter(([t])=>!t.startsWith("CLAUDE_MEM_")))}function Tr(){if(process.env.CLAUDE_MEM_DATA_DIR)return J(process.env.CLAUDE_MEM_DATA_DIR);let e=Yn(Hc(),".claude-mem"),t=Yn(e,"settings.json");try{if(Bc(t)){let r=Ve(t);if(r===null||typeof r!=="object"||Array.isArray(r))return e;let n=Ne(r);if(typeof n.CLAUDE_MEM_DATA_DIR==="string"&&n.CLAUDE_MEM_DATA_DIR)return J(n.CLAUDE_MEM_DATA_DIR)}}catch{}return e}function Vc(){return jc(Kc(import.meta.url))}var ap=Vc(),w=Tr(),Zc=x(Gc(),".claude"),qc=process.env.CLAUDE_CONFIG_DIR||Zc,cp=x(qc,"plugins","marketplaces","thedotmack"),Yc=x(w,"logs"),Ct=x(w,"settings.json"),Qn="claude-mem.db";var gr=x(w,Qn),Jc=x(w,"observer-sessions"),Ee=Wc(Jc);var Jn=448;function Ze(e){if(zc(e,{recursive:!0,mode:Jn}),process.platform==="win32")return;try{Xc(e,Jn)}catch{}}var Sr={dataDir:()=>w,workerPid:()=>x(w,"worker.pid"),workerHeartbeat:()=>x(w,"worker-heartbeat.json"),serverPid:()=>x(w,".server-beta.pid"),serverPort:()=>x(w,".server-beta.port"),serverRuntime:()=>x(w,".server-beta.runtime.json"),settings:()=>x(w,"settings.json"),teamApps:()=>x(w,"teambrain-apps.json"),database:()=>x(w,Qn),backups:()=>x(w,"backups","auto"),pendingRestore:()=>x(w,"backups","restore-pending.json"),lastRestore:()=>x(w,"backups","last-restore.json"),combinedCerts:()=>x(w,"combined_certs.pem"),transcriptsConfig:()=>x(w,"transcript-watch.json"),transcriptsState:()=>x(w,"transcript-watch-state.json"),corpora:()=>x(w,"corpora"),supervisorRegistry:()=>x(w,"supervisor.json"),envFile:()=>x(w,".env"),logsDir:()=>Yc};import{closeSync as Qc,existsSync as es,fstatSync as eu,mkdirSync as tu,openSync as ru,statSync as nu,writeSync as su}from"fs";import{dirname as ou,join as iu}from"path";var Rr;((o)=>{o[o.DEBUG=0]="DEBUG";o[o.INFO=1]="INFO";o[o.WARN=2]="WARN";o[o.ERROR=3]="ERROR";o[o.SILENT=4]="SILENT"})(Rr||={});function au(e){let t=(e||"INFO").toString().toUpperCase(),r=Rr[t];return typeof r==="number"?r:1}var Ar=null;function ce(e){return e.replace(/\r/g,"\\r").replace(/\n/g,"\\n")}function cu(e){return"  "+e.replace(/\r/g,"\\r").replace(/\n(?![ \t]+at )/g,"\\n")}class ts{level=null;useColor;logFilePath=null;logFileInitialized=!1;logFileDate=null;logFd=null;constructor(){this.useColor=process.stdout.isTTY??!1}ensureLogFileInitialized(){let e=new Date().toISOString().split("T")[0];if(this.logFileInitialized&&this.logFileDate===e)return;let t=this.logFileDate!==e;this.closeLogFd(),this.logFileInitialized=!1,this.logFileDate=e;try{let r=Sr.logsDir();if(!es(r))Ze(r);this.logFilePath=iu(r,`claude-mem-${e}.log`),this.logFileInitialized=!0}catch(r){if(t)console.error("[LOGGER] Failed to initialize log file:",r instanceof Error?r.message:String(r));this.logFilePath=null}}closeLogFd(){if(this.logFd===null)return;try{Qc(this.logFd)}catch{}this.logFd=null}appendLine(e,t){if(this.logFd!==null){let r=!1;try{let n=eu(this.logFd),s=nu(e);r=n.ino===s.ino&&n.dev===s.dev}catch{}if(!r)this.closeLogFd()}if(this.logFd===null)tu(ou(e),{recursive:!0}),this.logFd=ru(e,"a");try{let r=Buffer.from(t,"utf8");while(r.length>0){let n=su(this.logFd,r);if(n<=0)throw Error("log write accepted 0 bytes");r=r.subarray(n)}}catch(r){throw this.closeLogFd(),r}}getLevel(){if(this.level===null)try{let e=Sr.settings();if(es(e)){let t=Ne(Ve(e));this.level=au(t.CLAUDE_MEM_LOG_LEVEL)}else this.level=1}catch(e){console.error("[LOGGER] Failed to load log level from settings:",e instanceof Error?e.message:String(e)),this.level=1}return this.level}safeStringify(e,t,r=6){let n=new WeakSet,s=(o,i)=>{if(typeof o==="bigint")return`${o}n`;if(o===null||typeof o!=="object")return o;let c=o.toJSON,a=typeof c==="function"?c.call(o):o;if(typeof a==="bigint")return`${a}n`;if(a===null||typeof a!=="object")return a;if(n.has(a))return"[Circular]";if(i>=r)return Array.isArray(a)?"[Array]":"[Object]";n.add(a);try{if(Array.isArray(a))return a.map((u)=>s(u,i+1));let d={};for(let u of Object.keys(a))try{d[u]=s(a[u],i+1)}catch{d[u]="[unreadable]"}return d}finally{n.delete(a)}};try{return JSON.stringify(s(e,0),null,t)??String(e)}catch{return Array.isArray(e)?`[${e.length} items]`:"[unserializable]"}}formatData(e){if(e===null||e===void 0)return"";if(typeof e==="string")return e;if(typeof e==="number")return e.toString();if(typeof e==="boolean")return e.toString();if(typeof e==="object"){if(e instanceof Error)return this.getLevel()===0?`${e.message}
${e.stack}`:e.message;if(Array.isArray(e))return`[${e.length} items]`;let t=Object.keys(e);if(t.length===0)return"{}";if(t.length<=3)return this.safeStringify(e);return`{${t.length} keys: ${t.slice(0,3).join(", ")}...}`}return String(e)}formatTool(e,t){if(!t)return e;let r=t;if(typeof t==="string")try{r=JSON.parse(t)}catch{r=t}if(r===null)return e;if(e==="Bash"&&r.command)return`${e}(${r.command})`;if(r.file_path)return`${e}(${r.file_path})`;if(r.notebook_path)return`${e}(${r.notebook_path})`;if(e==="Glob"&&r.pattern)return`${e}(${r.pattern})`;if(e==="Grep"&&r.pattern)return`${e}(${r.pattern})`;if(r.url)return`${e}(${r.url})`;if(r.query)return`${e}(${r.query})`;if(e==="Task"){if(r.subagent_type)return`${e}(${r.subagent_type})`;if(r.description)return`${e}(${r.description})`}if(e==="Skill"&&r.skill)return`${e}(${r.skill})`;if(e==="LSP"&&r.operation)return`${e}(${r.operation})`;return e}formatTimestamp(e){let t=e.getFullYear(),r=String(e.getMonth()+1).padStart(2,"0"),n=String(e.getDate()).padStart(2,"0"),s=String(e.getHours()).padStart(2,"0"),o=String(e.getMinutes()).padStart(2,"0"),i=String(e.getSeconds()).padStart(2,"0"),c=String(e.getMilliseconds()).padStart(3,"0");return`${t}-${r}-${n} ${s}:${o}:${i}.${c}`}log(e,t,r,n,s){if(e<this.getLevel())return;this.ensureLogFileInitialized();let o=this.formatTimestamp(new Date),i=Rr[e].padEnd(5),c=t.padEnd(6),a="";if(n?.correlationId)a=`[${ce(String(n.correlationId))}] `;else if(n?.sessionId)a=`[session-${ce(String(n.sessionId))}] `;let d="";if(s!==void 0&&s!==null)if(s instanceof Error){if(d=` ${ce(s.message)}`,this.getLevel()===0&&s.stack)d+=`
${cu(s.stack)}`}else if(this.getLevel()===0&&typeof s==="object")d=`
`+this.safeStringify(s,2);else d=" "+ce(this.formatData(s));let u="";if(n){let{sessionId:E,memorySessionId:p,correlationId:h,...T}=n;if(Object.keys(T).length>0)u=` {${Object.entries(T).map(([g,C])=>{if(typeof C!=="object"||C===null||C instanceof Error||C instanceof Date)return`${ce(g)}=${ce(String(C))}`;return`${ce(g)}=${ce(Array.isArray(C)?this.safeStringify(C):this.formatData(C))}`}).join(", ")}}`}let l=`[${o}] [${i}] [${c}] ${a}${ce(r)}${u}${d}`;if(this.logFilePath)try{this.appendLine(this.logFilePath,l+`
`)}catch(E){let p=E instanceof Error?E:Error(String(E));De(`[LOGGER] Failed to write to log file: ${p.message}
${p.stack??""}
`)}else De(l+`
`)}debug(e,t,r,n){this.log(0,e,t,r,n)}info(e,t,r,n){this.log(1,e,t,r,n)}warn(e,t,r,n){this.log(2,e,t,r,n)}setErrorSink(e){Ar=e}error(e,t,r,n){this.log(3,e,t,r,n),this.routeErrorToSink(t,r,n)}routeErrorToSink(e,t,r){try{if(!Ar||!(r instanceof Error))return;Ar(r)}catch{}}dataIn(e,t,r,n){this.info(e,`→ ${t}`,r,n)}dataOut(e,t,r,n){this.info(e,`← ${t}`,r,n)}success(e,t,r,n){this.info(e,`✓ ${t}`,r,n)}failure(e,t,r,n){this.error(e,`✗ ${t}`,r,n)}}var m=new ts;import{createHash as uu}from"node:crypto";function rs(e,t,r,n){return"history-"+uu("sha256").update(JSON.stringify([e,t,r,n])).digest("hex")}function ns(e,t){return t===e||t.startsWith(e+"-")}function se(e){let t=e.projects?.length?e.projects:e.project?[e.project]:[];return[...new Set(t.filter((r)=>r.trim().length>0))]}function oe(e,t,r){let n=t.map(()=>"?").join(",");if(!r.includeMerged)return{sql:`${e}.project COLLATE NOCASE IN (${n})`,params:[...t]};return{sql:`(${e}.project COLLATE NOCASE IN (${n}) OR ${e}.merged_into_project COLLATE NOCASE IN (${n}))`,params:[...t,...t]}}function qe(e){return e.replace(/[A-Z]/g,(t)=>t.toLowerCase())}function Ye(e,t,{includeStoredSpellings:r=!0}={}){let n=se({projects:t});if(n.length===0)return[];return e.transaction(()=>{let s=new Set(n),o=new Set(n.map(qe));for(;;){let i=!1;for(let c of du(e,[...s],r)){let a=qe(c);if(r||!o.has(a))s.add(c);if(!o.has(a))o.add(a),i=!0}if(!i)return[...s]}})()}function du(e,t,r){let n=t.map((i,c)=>`?${c+1}`).join(","),s=r?[`SELECT DISTINCT project AS key FROM sdk_sessions WHERE project COLLATE NOCASE IN (${n})`,`SELECT DISTINCT project FROM observations WHERE project COLLATE NOCASE IN (${n})`,`SELECT DISTINCT merged_into_project FROM observations WHERE merged_into_project COLLATE NOCASE IN (${n})`,`SELECT DISTINCT project FROM session_summaries WHERE project COLLATE NOCASE IN (${n})`,`SELECT DISTINCT merged_into_project FROM session_summaries WHERE merged_into_project COLLATE NOCASE IN (${n})`]:[];s.push(`SELECT candidates.key FROM (
        SELECT DISTINCT project AS key FROM observations WHERE merged_into_project COLLATE NOCASE IN (${n})
        UNION
        SELECT DISTINCT project AS key FROM session_summaries WHERE merged_into_project COLLATE NOCASE IN (${n})
      ) candidates
      WHERE candidates.key COLLATE NOCASE NOT IN (${n})
        AND NOT EXISTS (
        SELECT 1 FROM observations
        WHERE project COLLATE NOCASE = candidates.key AND rowid NOT IN (
          SELECT rowid FROM observations WHERE merged_into_project COLLATE NOCASE IN (${n})
        )
      ) AND NOT EXISTS (
        SELECT 1 FROM session_summaries
        WHERE project COLLATE NOCASE = candidates.key AND rowid NOT IN (
          SELECT rowid FROM session_summaries WHERE merged_into_project COLLATE NOCASE IN (${n})
        )
      )`);let o=e.prepare(s.join(" UNION "));try{return o.all(...t).map((c)=>c.key)}finally{o.finalize()}}function Je(e,t,r){let n=se(t);if(n.length>0)return oe(e,n,r);if(t.viewerSearch)return{sql:`${e}.project != ?`,params:[Ee]};return}function Nr(e,t){let r=t.viewerSearch?Ye(e,se(t)):t.projects;return Je("s",{...t,projects:r},{includeMerged:!1})}var ss=1e4;var Qe=1000000000000;function z(e){return`CASE WHEN ${e} < ${Qe} THEN ${e} * 1000 ELSE ${e} END`}var Or=z("up.created_at_epoch"),os=`(${Or} + ${ss})`;function is(e){let t=e==="seconds",r=t?`(${Or} / 1000.0)`:Or,n=t?`(${os} / 1000.0)`:os;return`
    SELECT 1
    FROM user_prompts duplicate
    WHERE duplicate.native_prompt_id IS NULL
      AND duplicate.session_db_id = up.session_db_id
      AND duplicate.prompt_text = up.prompt_text
      AND duplicate.created_at_epoch ${t?"<":">="} ${Qe}
      AND duplicate.created_at_epoch BETWEEN ${r} AND ${n}
      AND (duplicate.created_at_epoch > ${r} OR duplicate.id > up.id)`}var et=`
  (up.native_prompt_id IS NOT NULL OR NOT EXISTS (
    ${is("milliseconds")}
    UNION ALL
    ${is("seconds")}
  ))
`;var lu={hasToolError:!1,validationIssueCount:0};function _u(e){let t=e;if(typeof t==="string"){if(!t.trim())return null;try{t=JSON.parse(t)}catch{return null}}if(t===null||typeof t!=="object"||Array.isArray(t))return null;return t}function Eu(e){return typeof e==="number"&&Number.isSafeInteger(e)&&e>0?e:0}function br(e){let t=`${e}.metadata`,r=`json_extract(${t}, '$.validationIssueCount')`;return`(CASE WHEN json_valid(${t}) THEN (
    CASE WHEN json_type(${t}) = 'object' THEN (
      (json_type(${t}, '$.is_error') = 'true' AND json_extract(${t}, '$.is_error') = 1)
      OR (json_type(${t}, '$.validationIssues') = 'array' AND json_array_length(${t}, '$.validationIssues') > 0)
      OR (
        json_type(${t}, '$.validationIssueCount') IN ('integer', 'real')
        AND ${r} > 0
        AND ${r} <= ${Number.MAX_SAFE_INTEGER}
        AND CAST(${r} AS INTEGER) = ${r}
      )
    ) ELSE 0 END
  ) ELSE 0 END)`}function Ir(e){let t=_u(e);if(!t)return{...lu};let r=Array.isArray(t.validationIssues)?t.validationIssues.length:0,n=r>0?r:Eu(t.validationIssueCount);return{hasToolError:t.is_error===!0||n>0,validationIssueCount:n}}import{createHash as Lr}from"crypto";function Cr(e){return typeof e==="string"&&e.trim()!==""}function cs(e,t,r){let n=[e||"",t||"",r||""];return n.some((s)=>s.includes("\x00"))?"tuple-"+Lr("sha256").update(JSON.stringify(n)).digest("hex"):yr(e,t,r)}function yr(e,t,r){return Lr("sha256").update([e||"",t||"",r||""].join("\x00")).digest("hex").slice(0,16)}function as(e){if(typeof e!=="string")return e??[];try{return JSON.parse(e)}catch{return e}}function ve(e,t){return"details-"+Lr("sha256").update(JSON.stringify([e,t.type,t.subtitle??null,as(t.facts),as(t.concepts)])).digest("hex")}function Dr(e){if(!e)return[];try{let t=JSON.parse(e);return Array.isArray(t)?t:[String(t)]}catch(t){return m.debug("DB","File list is not JSON; treating value as a single path",{value:e},t instanceof Error?t:Error(String(t))),[e]}}function us(e){if(!e)return[];try{let t=JSON.parse(e);if(!Array.isArray(t))return[];return t.filter((r)=>typeof r==="string"&&r.length>0)}catch{return[]}}function ds(e,t,r,n){e.prepare("DELETE FROM observation_files WHERE observation_id = ?").run(t);let s=new Set([...us(r),...us(n)]);if(s.size===0)return;let o=e.prepare("INSERT OR IGNORE INTO observation_files(path, observation_id) VALUES (?, ?)");for(let i of s)o.run(i,t)}function ls(e){if(!e)return[];try{let t=JSON.parse(e);if(!Array.isArray(t))return[];return t.filter((r)=>typeof r==="string"&&r.length>0)}catch{return[]}}function vr(e=new Date){return e.toISOString().slice(0,10)}function _s(e,t=new Date,r=10){let n=vr(t);if(e.includes(n))return e;let s=[...e,n];return s.length>r?s.slice(s.length-r):s}function Es(e){let t=vr(new Date(e));return{dates:JSON.stringify([t]),lastReinforced:t}}function Me(e,t,r=new Date){let n=e.prepare("SELECT reinforcement_dates FROM observations WHERE id = ?").get(t);if(!n)return!1;let s=ls(n.reinforcement_dates),o=_s(s,r);if(o===s)return!1;return e.prepare("UPDATE observations SET reinforcement_dates = ?, last_reinforced = ? WHERE id = ?").run(JSON.stringify(o),o[o.length-1],t),!0}import{createHash as Su}from"crypto";var R="claude";function pu(e){return["antigravity-cli","antigravity","antigravity-ide","agy"].includes(e)}function mu(e){return e.trim().toLowerCase().replace(/\s+/g,"-")}function I(e){if(!e)return"claude";let t=mu(e);if(!t)return"claude";if(t==="transcript")return"codex";if(t.includes("codex"))return"codex";if(t.includes("cursor"))return"cursor";if(t.includes("claude"))return"claude";if(t.includes("kimi"))return"kimi";if(t==="pi-mono")return"pi";if(pu(t)||t.startsWith("antigravity-"))return"antigravity-cli";return t}function ps(e){let t=["claude","codex","antigravity-cli","cursor","kimi"];return[...e].sort((r,n)=>{let s=t.indexOf(r),o=t.indexOf(n);if(s!==-1||o!==-1){if(s===-1)return 1;if(o===-1)return-1;return s-o}return r.localeCompare(n)})}var fu=new Set(["dumb_search","claude_mem_search","claude_mem_timeline","claude_mem_get_observations","mem_search","search","timeline","get_observations","get_summaries","get_tool_uses","get_transcript_segment","reobserve_transcript","save_meta_observation","session_start_context","observation_search","observation_context","memory_search","memory_context","get_review_stack","import_review_cards"]),hu=/(?:^|[-_:./])(?:claude[-_]mem|mcp[-_]search|cmem)(?:$|[-_:./])/i;function Tu(e){return hu.test(e)}function gu(e){if(!e.startsWith("mcp__"))return null;let t=e.split("__");if(t.length<3||!Tu(t[1]))return null;return t.slice(2).join("__")}function Mr(e){if(!e)return!1;if(e.startsWith("memory_"))return!0;if(e==="claude_mem_search"||e==="claude_mem_timeline"||e==="claude_mem_get_observations")return!0;if(e==="dumb_search"||e==="mem_search"||e==="get_summaries")return!0;if(e==="get_transcript_segment"||e==="reobserve_transcript"||e==="save_meta_observation")return!0;if(e==="get_review_stack"||e==="import_review_cards")return!0;let t=gu(e);return t!==null&&fu.has(t)}var Au=65536;function ms(e,t=Au){let r=Buffer.byteLength(e,"utf8");if(r<=t)return e;let n=Buffer.allocUnsafe(t),s=n.write(e,"utf8");return`${n.subarray(0,s).toString("utf8")}…[truncated: ${r} bytes]`}function Ru(e,t,r){return Su("sha256").update(e||"").update("\x00").update(t||"").update("\x00").update(r||"").digest("hex").slice(0,16)}function fs(e){if(e.run(`
    CREATE TABLE IF NOT EXISTS tool_uses (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      tool_use_id TEXT NOT NULL,
      content_session_id TEXT NOT NULL,
      memory_session_id TEXT,
      session_db_id INTEGER,
      project TEXT NOT NULL,
      platform_source TEXT NOT NULL DEFAULT '${R}',
      tool_name TEXT NOT NULL,
      tool_input TEXT,
      tool_response TEXT,
      cwd TEXT,
      prompt_number INTEGER,
      agent_type TEXT,
      agent_id TEXT,
      observation_id INTEGER,
      or_generation_id TEXT,
      or_session_id TEXT,
      content_hash TEXT,
      created_at TEXT NOT NULL,
      created_at_epoch INTEGER NOT NULL,
      UNIQUE(platform_source, content_session_id, tool_use_id)
    )
  `),e.transaction(()=>{let r=e.query("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'tool_uses'").get(),n=/UNIQUE\s*\(\s*content_session_id\s*,\s*tool_use_id\s*\)/i;if(!n.test(r.sql))return;let s=e.query(`SELECT sql FROM sqlite_master
      WHERE tbl_name = 'tool_uses' AND type IN ('index', 'trigger') AND sql IS NOT NULL`).all(),o=e.query("SELECT seq FROM sqlite_sequence WHERE name = 'tool_uses'").get();e.run(r.sql.replace(/^CREATE TABLE\s+(?:"tool_uses"|tool_uses)\s*\(/i,"CREATE TABLE tool_uses_platform_new (").replace(n,"UNIQUE(platform_source, content_session_id, tool_use_id)")),e.run("INSERT INTO tool_uses_platform_new SELECT * FROM tool_uses"),e.run("DROP TABLE tool_uses"),e.run("ALTER TABLE tool_uses_platform_new RENAME TO tool_uses");for(let i of s)e.run(i.sql);if(o)e.run("UPDATE sqlite_sequence SET seq = MAX(seq, ?) WHERE name = 'tool_uses'",[o.seq])}).immediate(),!e.query("PRAGMA table_info(tool_uses)").all().some((r)=>r.name==="mcp_tool_name"))e.run("ALTER TABLE tool_uses ADD COLUMN mcp_tool_name TEXT");e.run("CREATE INDEX IF NOT EXISTS idx_tool_uses_project ON tool_uses(project)"),e.run("CREATE INDEX IF NOT EXISTS idx_tool_uses_project_nocase_created ON tool_uses(project COLLATE NOCASE, created_at_epoch DESC, id DESC)"),e.run("CREATE INDEX IF NOT EXISTS idx_tool_uses_memory_session ON tool_uses(memory_session_id)"),e.run("CREATE INDEX IF NOT EXISTS idx_tool_uses_content_session ON tool_uses(content_session_id)"),e.run("CREATE INDEX IF NOT EXISTS idx_tool_uses_session_db_id ON tool_uses(session_db_id)"),e.run("CREATE INDEX IF NOT EXISTS idx_tool_uses_tool_name ON tool_uses(tool_name)"),e.run("CREATE INDEX IF NOT EXISTS idx_tool_uses_created_at_epoch ON tool_uses(created_at_epoch)"),e.run("CREATE INDEX IF NOT EXISTS idx_tool_uses_observation_id ON tool_uses(observation_id)"),e.run("CREATE INDEX IF NOT EXISTS idx_tool_uses_or_generation_id ON tool_uses(or_generation_id)")}function hs(e,t){if(!t.toolUseId||!t.contentSessionId||!t.toolName)return null;if(Mr(t.toolName))return null;let r=t.createdAtEpoch??Date.now(),n=new Date(r).toISOString(),s=Ru(t.toolName,t.toolInput,t.toolResponse),o=t.toolInput!=null?ms(t.toolInput):null,i=t.toolResponse!=null?ms(t.toolResponse):null,c=e.prepare(`
    INSERT INTO tool_uses (
      tool_use_id, content_session_id, memory_session_id, session_db_id, project,
      platform_source, tool_name, tool_input, tool_response, cwd, prompt_number,
      agent_type, agent_id, or_generation_id, or_session_id, content_hash,
      mcp_tool_name, created_at, created_at_epoch
    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(platform_source, content_session_id, tool_use_id) DO UPDATE SET
      memory_session_id = CASE WHEN tool_uses.observation_id IS NULL
        THEN COALESCE(excluded.memory_session_id, tool_uses.memory_session_id)
        ELSE tool_uses.memory_session_id END,
      session_db_id     = COALESCE(excluded.session_db_id, tool_uses.session_db_id),
      project           = CASE WHEN excluded.project != '' THEN excluded.project ELSE tool_uses.project END,
      platform_source   = excluded.platform_source,
      tool_input        = COALESCE(excluded.tool_input, tool_uses.tool_input),
      tool_response     = COALESCE(excluded.tool_response, tool_uses.tool_response),
      cwd               = COALESCE(excluded.cwd, tool_uses.cwd),
      prompt_number     = COALESCE(excluded.prompt_number, tool_uses.prompt_number),
      agent_type        = COALESCE(excluded.agent_type, tool_uses.agent_type),
      agent_id          = COALESCE(excluded.agent_id, tool_uses.agent_id),
      or_generation_id  = COALESCE(excluded.or_generation_id, tool_uses.or_generation_id),
      or_session_id     = COALESCE(excluded.or_session_id, tool_uses.or_session_id),
      mcp_tool_name     = COALESCE(excluded.mcp_tool_name, tool_uses.mcp_tool_name),
      content_hash      = excluded.content_hash
    RETURNING id
  `).all(t.toolUseId,t.contentSessionId,t.memorySessionId??null,t.sessionDbId??null,t.project??"",I(t.platformSource),t.toolName,o,i,t.cwd??null,t.promptNumber??null,t.agentType??null,t.agentId??null,t.orGenerationId??null,t.orSessionId??null,s,t.mcpToolName??null,n,r)[0]??null;return c?c.id:null}function Ts(e,t){let r=t.toolUseIds.filter((o)=>typeof o==="string"&&o.length>0);if(r.length===0)return 0;let n=r.map(()=>"?").join(","),s=e.prepare(`
    UPDATE tool_uses
    SET observation_id = COALESCE(observation_id, ?),
        memory_session_id = CASE WHEN observation_id IS NULL
          THEN COALESCE(?, memory_session_id)
          ELSE COALESCE(memory_session_id, ?)
        END
    WHERE content_session_id = ?
      AND platform_source = ?
      AND tool_use_id IN (${n})
      AND (observation_id IS NULL OR observation_id = ?)
  `).run(t.observationId,t.memorySessionId??null,t.memorySessionId??null,t.contentSessionId,I(t.platformSource),...r,t.observationId);return Number(s.changes??0)}function gs(e){if(!e)return null;return{clause:`COALESCE(NULLIF(platform_source, ''), '${R}') = ?`,param:I(e)}}var Nu=100;function Ss(e,t,r={}){let n=[],s=[];for(let l of t){if(typeof l==="number"&&Number.isInteger(l)){n.push(l);continue}if(typeof l==="string"&&l.trim().length>0){let E=Number(l);if(Number.isInteger(E)&&String(E)===l.trim())n.push(E);s.push(l.trim())}}if(n.length===0&&s.length===0)return[];let o=[],i=[];if(n.length>0)o.push(`id IN (${n.map(()=>"?").join(",")})`),i.push(...n);if(s.length>0)o.push(`tool_use_id IN (${s.map(()=>"?").join(",")})`),i.push(...s);let c=[`(${o.join(" OR ")})`],a=se(r);if(a.length){let l=oe("tool_uses",a,{includeMerged:!1});c.push(l.sql),i.push(...l.params)}if(r.contentSessionId)c.push("content_session_id = ?"),i.push(r.contentSessionId);let d=gs(r.platformSource);if(d)c.push(d.clause),i.push(d.param);let u=r.limit&&r.limit>0?Math.floor(r.limit):Nu;return e.prepare(`
    SELECT * FROM tool_uses
    WHERE ${c.join(" AND ")}
    ORDER BY created_at_epoch DESC
    LIMIT ${u}
  `).all(...i)}function As(e,t={}){return Ns(e,t,"*")}function Rs(e,t={}){return Ns(e,t,`
    id, tool_use_id, tool_name, project, content_session_id, memory_session_id,
    platform_source, agent_id, agent_type, observation_id, or_generation_id,
    or_session_id, prompt_number, created_at, created_at_epoch,
    COALESCE(length(CAST(tool_input AS BLOB)), 0) AS tool_input_bytes,
    COALESCE(length(CAST(tool_response AS BLOB)), 0) AS tool_response_bytes
  `)}function Ns(e,t,r){let n=[],s=[];if(t.project)n.push("project COLLATE NOCASE = ?"),s.push(t.project);if(t.contentSessionId)n.push("content_session_id = ?"),s.push(t.contentSessionId);if(t.memorySessionId)n.push("memory_session_id = ?"),s.push(t.memorySessionId);if(typeof t.sessionDbId==="number")n.push("session_db_id = ?"),s.push(t.sessionDbId);if(t.toolName){let u=Array.isArray(t.toolName)?t.toolName:[t.toolName];if(u.length>0)n.push(`tool_name IN (${u.map(()=>"?").join(",")})`),s.push(...u)}if(t.agentId)n.push("agent_id = ?"),s.push(t.agentId);let o=gs(t.platformSource);if(o)n.push(o.clause),s.push(o.param);if(typeof t.dateStart==="number")n.push("created_at_epoch >= ?"),s.push(t.dateStart);if(typeof t.dateEnd==="number")n.push("created_at_epoch <= ?"),s.push(t.dateEnd);let i=n.length>0?`WHERE ${n.join(" AND ")}`:"",c=t.orderBy==="date_asc"?"ASC":"DESC",a=Math.min(Math.max(Math.floor(t.limit??50),1),500),d=Math.max(Math.floor(t.offset??0),0);return e.prepare(`
    SELECT ${r} FROM tool_uses
    ${i}
    ORDER BY created_at_epoch ${c}, id ${c}
    LIMIT ${a} OFFSET ${d}
  `).all(...s)}function Os(e,t={}){let r=[],n=[];if(t.project)r.push("project COLLATE NOCASE = ?"),n.push(t.project);if(t.contentSessionId)r.push("content_session_id = ?"),n.push(t.contentSessionId);if(t.agentId)r.push("agent_id = ?"),n.push(t.agentId);if(typeof t.dateStart==="number")r.push("created_at_epoch >= ?"),n.push(t.dateStart);if(typeof t.dateEnd==="number")r.push("created_at_epoch <= ?"),n.push(t.dateEnd);let s=r.length>0?`WHERE ${r.join(" AND ")}`:"";return e.prepare(`
    SELECT tool_name, COUNT(DISTINCT tool_use_id) AS uses
    FROM tool_uses
    ${s}
    GROUP BY tool_name
    ORDER BY uses DESC, tool_name ASC
  `).all(...n)}function bs(e){e.run(`CREATE TABLE IF NOT EXISTS remote_deliverable_reviews (
    platform_source TEXT NOT NULL, content_session_id TEXT NOT NULL, card_key TEXT PRIMARY KEY
  )`),e.run("CREATE INDEX IF NOT EXISTS idx_remote_deliverable_reviews_session ON remote_deliverable_reviews(platform_source, content_session_id)"),e.run(`
    CREATE TABLE IF NOT EXISTS deliverables (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      project TEXT NOT NULL,
      content_session_id TEXT NOT NULL,
      platform_source TEXT NOT NULL,
      agent_id TEXT,
      title TEXT NOT NULL,
      kind TEXT NOT NULL,
      source_path TEXT NOT NULL,
      bucket_path TEXT NOT NULL,
      bytes INTEGER NOT NULL,
      sha256 TEXT NOT NULL,
      declared INTEGER NOT NULL DEFAULT 0,
      list_name TEXT,
      field TEXT,
      tool_use_id TEXT,
      occurred_at_epoch INTEGER NOT NULL,
      created_at TEXT NOT NULL,
      created_at_epoch INTEGER NOT NULL
    )
  `),e.run("CREATE UNIQUE INDEX IF NOT EXISTS ux_deliverables_session_copy ON deliverables(platform_source, content_session_id, bucket_path)"),e.run("CREATE INDEX IF NOT EXISTS idx_deliverables_project ON deliverables(project COLLATE NOCASE, created_at_epoch)"),e.run("CREATE INDEX IF NOT EXISTS idx_deliverables_created ON deliverables(created_at_epoch DESC)"),e.run(`CREATE TABLE IF NOT EXISTS deliverable_review_files (
    deliverable_id INTEGER PRIMARY KEY REFERENCES deliverables(id) ON DELETE CASCADE,
    card_key TEXT NOT NULL UNIQUE,
    preview_due INTEGER
  )`),e.run("CREATE INDEX IF NOT EXISTS idx_deliverable_review_previews ON deliverable_review_files(preview_due) WHERE preview_due IS NOT NULL"),e.run("CREATE TABLE IF NOT EXISTS deliverable_review_backfill (singleton INTEGER PRIMARY KEY CHECK(singleton=1), last_id INTEGER NOT NULL)")}function Is(e,t){let r=t.createdAtEpoch??Date.now(),n=e.prepare(`
    INSERT OR IGNORE INTO deliverables (
      project, content_session_id, platform_source, agent_id, title, kind, source_path, bucket_path, bytes, sha256,
      declared, list_name, field, tool_use_id, occurred_at_epoch, created_at, created_at_epoch
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
  `).run(t.project,t.contentSessionId,t.platformSource,t.agentId??null,t.title,t.kind,t.sourcePath,t.bucketPath,t.bytes,t.sha256,t.declared?1:0,t.listName??null,t.field??null,t.toolUseId??null,t.occurredAtEpoch,new Date(r).toISOString(),r);if(n.changes>0){let o=Number(n.lastInsertRowid);return m.debug("DB","Deliverable recorded",{id:o,project:t.project,bucketPath:t.bucketPath}),{id:o,inserted:!0}}if(t.declared)e.prepare(`
      UPDATE deliverables SET declared = 1, title = ?, kind = ?, agent_id = ?,
        source_path = ?, list_name = ?, field = ?, tool_use_id = ?, occurred_at_epoch = ?
      WHERE platform_source = ? AND content_session_id = ? AND bucket_path = ? AND declared = 0
    `).run(t.title,t.kind,t.agentId??null,t.sourcePath,t.listName??null,t.field??null,t.toolUseId??null,t.occurredAtEpoch,t.platformSource,t.contentSessionId,t.bucketPath);return{id:e.prepare("SELECT id FROM deliverables WHERE platform_source = ? AND content_session_id = ? AND bucket_path = ?").get(t.platformSource,t.contentSessionId,t.bucketPath)?.id??0,inserted:!1}}function Ls(e,t){if(!Number.isSafeInteger(t)||t<1)return null;return e.prepare("SELECT * FROM deliverables WHERE id = ?").get(t)??null}import{existsSync as Ju,readFileSync as Qu}from"fs";import{readFileSync as Hs,existsSync as we,writeFileSync as Pu}from"fs";import{basename as $u,dirname as xr,join as st}from"path";import{homedir as Ps,hostname as Fu}from"os";var yt={HEALTH_CHECK:3000,API_REQUEST:30000,SESSION_INIT_HOOK_CAP:15000,SESSION_INIT_REQUEST:1e4,SESSION_INIT_REQUEST_MAX:14000,HOOK_READINESS_WAIT:1e4,POST_SPAWN_WAIT:15000,READINESS_WAIT:30000,PORT_IN_USE_WAIT:3000,POWERSHELL_COMMAND:1e4,WINDOWS_MULTIPLIER:1.5};function Ou(e=process.platform){return e==="win32"?8000:5000}function Cs(e=process.platform){return yt.SESSION_INIT_HOOK_CAP-Ou(e)}function ys(e){return process.platform==="win32"?Math.round(e*yt.WINDOWS_MULTIPLIER):e}import{parseEnv as Bu}from"util";var Ur={timeoutMs:600000,maxOutputTokens:16000};function Ds(e){try{return new URL(e).hostname.toLowerCase()==="openrouter.ai"}catch{return!1}}import{createHash as bu}from"crypto";import{existsSync as Iu,readFileSync as Lu}from"fs";import{homedir as Cu}from"os";import{join as vs,resolve as yu,win32 as Du}from"path";var vu=37700,Mu=37877,Uu="37777",wu=77,Ms=37954;function Us(){return process.env.CLAUDE_MEM_DATA_DIR||vs(Cu(),".claude-mem")}function ws(e){let t=vs(J(e),"settings.json");if(!Iu(t))return null;try{let r=JSON.parse(Lu(t,"utf8").replace(/^\uFEFF/,"")),n=r.env;return n&&typeof n==="object"&&!Array.isArray(n)&&Object.keys(n).some((s)=>s.startsWith("CLAUDE_MEM_"))?n:r}catch{return null}}function xu(e){return String(ws(e)?.CLAUDE_MEM_WORKER_PORT??"").trim()===Uu}function ku(e){let t=ws(e);return["CLAUDE_MEM_SERVER_URL","CLAUDE_MEM_SERVER_BETA_URL"].some((r)=>{let n=t?.[r];if(typeof n!=="string")return!1;try{return new URL(n).port===String(Ms)}catch{return!1}})}function xs(e=Us(),t={}){let r=t.platform??process.platform,n=t.uid===void 0?typeof process.getuid==="function"?process.getuid():null:t.uid;if(n!==null)return(n%100+100)%100;if(r==="win32"&&xu(e))return wu;let s=J(e,r),o=r==="win32"?Du.resolve(s):yu(s);if(r==="win32")o=o.toLowerCase();return bu("sha256").update(o,"utf8").digest().readUInt32BE(0)%100}function Dt(e,t){return vu+xs(e,t)}function ks(e){if(typeof e!=="string"&&typeof e!=="number")return null;let t=String(e).trim();if(!/^\d+$/.test(t))return null;let r=Number(t);if(!Number.isInteger(r)||r<1||r>65535)return null;return r}function vt(e=Us(),t={}){let r=t.platform??process.platform,n=t.uid===void 0?typeof process.getuid==="function"?process.getuid():null:t.uid;if(r==="win32"&&n===null&&ku(e))return Ms;return Mu+xs(e,t)}var Hu="security_alert",ju="sync-hub.black-pond-afbb.workers.dev",Wu="ziczmqtpmaxbornfghye.supabase.co",Gu="https://sync.cmem.ai",zu=new Set(["xiaomi/mimo-v2-flash:free","cohere/north-mini-code:free"]);function tt(e){return typeof e==="boolean"?String(e):e}var Xu=new Set(["claude-haiku-4-5-20251001","claude-haiku-4-5"]),Ku=new Set(["claude-sonnet-4-5","claude-sonnet-4-6"]);function Vu(e){let t=process.env.CLAUDE_MEM_ENV_FILE??st(xr(e),".env");try{if(!we(t))return!1;let r=Bu(Ke(Hs(t,"utf-8")));return Boolean(r.ANTHROPIC_BASE_URL)}catch{return!0}}function Zu(e,t){let r=e.CLAUDE_MEM_MODEL;if(typeof r!=="string")return null;let n=r.trim(),s=Xu.has(n)?"haiku":Ku.has(n)?"sonnet":null;if(s===null)return null;return(typeof e.CLAUDE_MEM_CLAUDE_AUTH_METHOD==="string"?e.CLAUDE_MEM_CLAUDE_AUTH_METHOD.trim():"")!=="gateway"&&!Vu(t)?s:null}function qu(e){let t=e.CLAUDE_MEM_OPENROUTER_MODEL;if(typeof t!=="string"||!zu.has(t.trim()))return!1;let r=typeof e.CLAUDE_MEM_OPENROUTER_BASE_URL==="string"?e.CLAUDE_MEM_OPENROUTER_BASE_URL.trim():"";return r===""||Ds(r)}var $s=180000,Fs=[{key:"CLAUDE_MEM_LLM_TIMEOUT_MS",legacy:"30000",markerTag:"llm-timeout-migrated-v1",unit:"ms",applyOnlyWhenSaved:!1},{key:"CLAUDE_MEM_FIELD_OPTIMIZE_TIMEOUT_MS",legacy:"30000",markerTag:"field-optimize-timeout-migrated-v1",unit:"ms",applyOnlyWhenSaved:!1},{key:"CLAUDE_MEM_MEDIA_CAPTURE_ENABLED",legacy:"false",markerTag:"media-capture-default-on-v1",unit:"",applyOnlyWhenSaved:!0},{key:"CLAUDE_MEM_OBSERVER_MAX_CONVERSATION_CHARS",legacy:"400000",markerTag:"observer-max-conversation-chars-v1",unit:" chars",applyOnlyWhenSaved:!1}];function nt(e,t){return st(xr(e),`.${$u(e)}.${t}`)}function ie(e,t){try{Pu(nt(e,t),new Date().toISOString(),{encoding:"utf-8",mode:384})}catch{}}var Mt=new Set,Ue="search-by-meaning-migrated-v1",rt="search-cosine-distance-migrated-v1",wr=new Set;function Bs(e,t=console.warn){if(wr.has(e))return;wr.add(e),t(`[SETTINGS] CLAUDE_MEM_CHROMA_MODE=remote is no longer supported; search by meaning is disabled (${e}). Set CLAUDE_MEM_SEARCH_BY_MEANING=true to use the local in-process index instead.`)}function Yu(e){if(typeof e!=="string")return null;let t=e.trim();if(t.length===0)return null;try{let r=new URL(t).hostname;if(r===ju||r===Wu)return Gu}catch{return null}return null}class ot{static DEFAULTS={CLAUDE_MEM_SKILLS_DISABLED:"",CLAUDE_MEM_HOOKS_MODULE_DISABLED:"false",CLAUDE_MEM_LAUNCHER:"auto",CLAUDE_MEM_MEMORY_SEARCH_HOOK_ENABLED:"true",CLAUDE_MEM_MEMORY_INSTRUCTIONS_ENABLED:"true",CLAUDE_MEM_MEMORY_WATCH_ROOTS:"",CLAUDE_MEM_MODEL:"haiku",CLAUDE_MEM_CONTEXT_OBSERVATIONS:"50",CLAUDE_MEM_SESSION_START_INCLUDE_ALL_SOURCES:"false",CLAUDE_MEM_CONTEXT_PROJECTS:"current",CLAUDE_MEM_WORKER_PORT:String(Dt()),CLAUDE_MEM_WORKER_HOST:"127.0.0.1",CLAUDE_MEM_WORKER_URL:"",CLAUDE_MEM_WORKER_INGEST_TOKEN:"",CLAUDE_MEM_WORKER_INGEST_MAX_BYTES:"5242880",CLAUDE_MEM_HOOK_SPOOL_TRANSPORT:"auto",CLAUDE_MEM_ALLOWED_ORIGINS:"",CLAUDE_MEM_PUBLIC_URL:"",CLAUDE_MEM_API_TIMEOUT_MS:String(ys(yt.API_REQUEST)),CLAUDE_MEM_SESSION_INIT_TIMEOUT_MS:String(Cs()),CLAUDE_MEM_HOOK_HANDOFF_TIMEOUT_MS:"250",CLAUDE_MEM_IDLE_EXIT_SEC:"0",CLAUDE_MEM_SKIP_TOOLS:"ListMcpResourcesTool,SlashCommand,Skill,TodoWrite,AskUserQuestion",CLAUDE_MEM_SKIP_BASH_PATTERNS:"",CLAUDE_MEM_SKIP_BASH_PATTERNS_MATCH_EVERY_SEGMENT:"false",CLAUDE_MEM_SKIP_SUBAGENT_OBSERVATIONS:"false",CLAUDE_MEM_SKIP_SUBAGENT_CONTEXT:"false",CLAUDE_MEM_SKIP_AGENT_TYPES:"",CLAUDE_MEM_CAPTURE_ADVISOR_CALLS:"false",CLAUDE_MEM_DELIVERABLES_ENABLED:"true",CLAUDE_MEM_PROVIDER:"claude",CLAUDE_MEM_PROVIDER_BY_SOURCE:"",CLAUDE_MEM_OBSERVER_ENABLED:"true",CLAUDE_MEM_OBSERVER_ACCOUNT:"",CLAUDE_MEM_MEDIA_CAPTURE_ENABLED:"true",CLAUDE_MEM_REVIEW_STACK_IMAGE_PREVIEWS:"false",CLAUDE_MEM_MEDIA_INFERENCE_ENABLED:"false",CLAUDE_MEM_CODEX_MODEL:"",CLAUDE_MEM_CODEX_PATH:"codex",CLAUDE_MEM_CODEX_REASONING_EFFORT:"low",CLAUDE_MEM_CODEX_MAX_CONCURRENT_AGENTS:"2",CLAUDE_MEM_CODEX_OBSERVATION_BATCH_SIZE:"8",CLAUDE_MEM_CODEX_OBSERVATION_BATCH_MAX_CHARS:"32000",CLAUDE_MEM_CLAUDE_OBSERVATION_BATCH_SIZE:"1",CLAUDE_MEM_CLAUDE_AUTH_METHOD:"subscription",CLAUDE_MEM_GEMINI_API_KEY:"",CLAUDE_MEM_GEMINI_API_KEYS:"",CLAUDE_MEM_GEMINI_MODEL:"gemini-flash-latest",CLAUDE_MEM_GEMINI_RATE_LIMITING_ENABLED:"true",CLAUDE_MEM_OPENROUTER_API_KEY:"",CLAUDE_MEM_OPENROUTER_API_KEYS:"",CLAUDE_MEM_OPENROUTER_MODEL:"meta/muse-ember-1.1:free",CLAUDE_MEM_OPENROUTER_BASE_URL:"",CLAUDE_MEM_OPENROUTER_TEMPERATURE:"",CLAUDE_MEM_OPENROUTER_SITE_URL:"",CLAUDE_MEM_OPENROUTER_APP_NAME:"claude-mem",CLAUDE_MEM_OPENROUTER_EXTRA_BODY:"",CLAUDE_MEM_OPENROUTER_REASONING_EFFORT:"",CLAUDE_MEM_OPENROUTER_OBSERVATION_BATCH_SIZE:"1",CLAUDE_MEM_OPENAI_COMPAT_PRESET:"",CLAUDE_MEM_OPENAI_COMPAT_API_KEY:"",CLAUDE_MEM_OPENAI_COMPAT_API_KEYS:"",CLAUDE_MEM_OPENAI_COMPAT_BASE_URL:"",CLAUDE_MEM_OPENAI_COMPAT_MODEL:"",CLAUDE_MEM_OPENAI_COMPAT_DEFAULT_MODEL:"",CLAUDE_MEM_OPENAI_COMPAT_MODEL_FROM_SESSION:"false",CLAUDE_MEM_OPENAI_COMPAT_MODEL_FROM_HOST:"false",CLAUDE_MEM_OPENAI_COMPAT_SESSION_ENDPOINTS:"",CLAUDE_MEM_OPENAI_COMPAT_REASONING_EFFORT:"",CLAUDE_MEM_OPENAI_COMPAT_REASONING:"",CLAUDE_MEM_OPENAI_COMPAT_EXTRA_BODY:"",CLAUDE_MEM_OPENAI_COMPAT_OBSERVATION_BATCH_SIZE:"1",CLAUDE_MEM_OPENAI_COMPAT_FALLBACK_MODELS:"",CLAUDE_MEM_OPENAI_COMPAT_FALLBACK_PRESET:"",CLAUDE_MEM_OPENAI_COMPAT_FALLBACK_BASE_URL:"",CLAUDE_MEM_OPENAI_COMPAT_FALLBACK_MODEL:"",CLAUDE_MEM_OPENAI_COMPAT_FALLBACK_API_KEY:"",CLAUDE_MEM_OPENAI_COMPAT_FALLBACK_API_KEYS:"",CLAUDE_MEM_OPENAI_COMPAT_PROFILES:"",CLAUDE_MEM_OPENAI_COMPAT_PRIMARY_PROFILE:"",CLAUDE_MEM_OPENAI_COMPAT_FALLBACK_PROFILE:"",CLAUDE_MEM_QUOTA_FALLBACK_PROVIDER:"claude",CLAUDE_MEM_QUOTA_FALLBACK_MODEL:"",CLAUDE_MEM_QUOTA_FALLBACK_AUTH_METHOD:"",CLAUDE_MEM_QUOTA_ALLOW_EXTRA_USAGE:"false",CLAUDE_MEM_QUOTA_THRESHOLD_FIVE_HOUR:"0.95",CLAUDE_MEM_QUOTA_THRESHOLD_SEVEN_DAY:"0.93",CLAUDE_MEM_QUOTA_THRESHOLD_SEVEN_DAY_OPUS:"0.93",CLAUDE_MEM_QUOTA_THRESHOLD_SEVEN_DAY_SONNET:"0.92",CLAUDE_MEM_QUOTA_THRESHOLD_OVERAGE:"0.95",CLAUDE_MEM_DATA_DIR:st(Ps(),".claude-mem"),CLAUDE_MEM_LOG_LEVEL:"INFO",CLAUDE_CODE_PATH:"",CLAUDE_MEM_CLAUDE_CONFIG_DIR:"",CLAUDE_MEM_OBSERVER_CLAUDE_CONFIG_DIR:"",CLAUDE_MEM_MODE:"code",CLAUDE_MEM_CONTEXT_SHOW_READ_TOKENS:"false",CLAUDE_MEM_CONTEXT_SHOW_WORK_TOKENS:"false",CLAUDE_MEM_CONTEXT_OBSERVATION_TYPES:"",CLAUDE_MEM_CONTEXT_OBSERVATION_CONCEPTS:"",CLAUDE_MEM_CONTEXT_FULL_COUNT:"0",CLAUDE_MEM_CONTEXT_FULL_FIELD:"narrative",CLAUDE_MEM_CONTEXT_SESSION_COUNT:"10",CLAUDE_MEM_CONTEXT_SHOW_LAST_SUMMARY:"true",CLAUDE_MEM_CONTEXT_SHOW_LAST_MESSAGE:"false",CLAUDE_MEM_CONTEXT_MAIN_AGENT_ONLY:"true",CLAUDE_MEM_BRANCH_SCOPED_MEMORY:"true",CLAUDE_MEM_REINFORCE_ALPHA:"0",CLAUDE_MEM_CONTEXT_SHOW_TERMINAL_OUTPUT:"true",CLAUDE_MEM_WELCOME_HINT_ENABLED:"true",CLAUDE_MEM_WORK_STATE_ENABLED:"true",CLAUDE_MEM_WORK_STATE_BATCH_ENABLED:"false",CLAUDE_MEM_COMPACTION_NOTE_ENABLED:"false",CLAUDE_MEM_ENRICH_ALL_TOOLS:"false",CLAUDE_MEM_AUTO_CLEAR_ENABLED:"false",CLAUDE_MEM_AUTO_CLEAR_PERCENT:"40",CLAUDE_MEM_FILE_READ_GATE_ENABLED:"true",CLAUDE_MEM_LINE_ANCHORS_ENABLED:"false",CLAUDE_MEM_PI_TOOL_HINT_ENABLED:"false",CLAUDE_MEM_FOLDER_CLAUDEMD_ENABLED:"false",CLAUDE_MEM_FOLDER_USE_LOCAL_MD:"false",CLAUDE_MEM_TRANSCRIPTS_ENABLED:"true",CLAUDE_MEM_TRANSCRIPTS_CONFIG_PATH:st(Ps(),".claude-mem","transcript-watch.json"),CLAUDE_MEM_CODEX_TRANSCRIPT_INGESTION:"false",CLAUDE_MEM_CODEX_SUBAGENT_INGESTION:"false",CLAUDE_MEM_MAX_CONCURRENT_AGENTS:"2",CLAUDE_MEM_OBSERVER_MAX_CONVERSATION_CHARS:"100000",CLAUDE_MEM_OBSERVER_THINKING:"disabled",CLAUDE_MEM_OBSERVER_CONTEXT_WINDOW:"",CLAUDE_MEM_OBSERVER_MAX_OUTPUT_TOKENS:"4096",CLAUDE_MEM_OBSERVE_BARE_PROMPTS:"false",CLAUDE_MEM_HOOK_FAIL_LOUD_THRESHOLD:"3",CLAUDE_MEM_REDACT_ENABLED:"false",CLAUDE_MEM_REDACT_DISABLED_BUILTINS:"",CLAUDE_MEM_REDACT_CUSTOM_PATTERNS:"[]",CLAUDE_MEM_REDACT_LOG_MATCHES:"false",CLAUDE_MEM_REDACT_GENERIC_ENABLED:"false",CLAUDE_MEM_EXCLUDED_PROJECTS:"",CLAUDE_MEM_PROJECT_ENVIRONMENTS:"[]",CLAUDE_MEM_FOLDER_MD_EXCLUDE:"[]",CLAUDE_MEM_FOLDER_MD_SKELETON_DENYLIST:"[]",CLAUDE_MEM_SEMANTIC_INJECT:"false",CLAUDE_MEM_SEMANTIC_INJECT_LIMIT:"5",CLAUDE_MEM_SEMANTIC_INJECT_MAX_PER_SESSION:"0",CLAUDE_MEM_SEMANTIC_INJECT_FORMAT:"narrative",CLAUDE_MEM_SEMANTIC_INJECT_RETRIEVAL:"",CLAUDE_MEM_SEMANTIC_INJECT_OBSERVATION_TYPES:"",CLAUDE_MEM_SEMANTIC_INJECT_OBSERVATION_CONCEPTS:"",CLAUDE_MEM_RULES_INJECT_MODE:"file",CLAUDE_MEM_RULES_STATIC_MAX_CHARS:"",CLAUDE_MEM_TIER_ROUTING_ENABLED:"true",CLAUDE_MEM_TIER_SIMPLE_MODEL:"haiku",CLAUDE_MEM_TIER_SUMMARY_MODEL:"",CLAUDE_MEM_TIER_FAST_MODEL:"haiku",CLAUDE_MEM_TIER_SMART_MODEL:"sonnet",CLAUDE_MEM_SERVER_VECTOR_SEARCH:"auto",CLAUDE_MEM_EMBEDDING_BACKFILL_THREADS:"",CLAUDE_MEM_EMBEDDING_PROCESS_NICE:"10",CLAUDE_MEM_EMBEDDING_BACKFILL_PAUSE_RATIO:"1",CLAUDE_MEM_EMBEDDING_MAX_THREADS:"",CLAUDE_MEM_EMBEDDING_MODEL:"all-MiniLM-L6-v2",CLAUDE_MEM_SEARCH_RECENCY_DAYS:"90",CLAUDE_MEM_SEARCH_MAX_DISTANCE:"",CLAUDE_MEM_SEARCH_BY_MEANING:"true",CLAUDE_MEM_CLOUD_SYNC_TOKEN:"",CLAUDE_MEM_CLOUD_SYNC_USER_ID:"",CLAUDE_MEM_CLOUD_SYNC_HUB_URL:"",CLAUDE_MEM_CLOUD_SYNC_DEVICE_ID:"",CLAUDE_MEM_CLOUD_SYNC_DEVICE_NAME:Fu(),CLAUDE_MEM_CLOUD_SYNC_WS:"true",CLAUDE_MEM_CLOUD_SYNC_KEEP_PULLING:"false",CLAUDE_MEM_CLOUD_SYNC_CONTENT_BATCH_SIZE:"40",CLAUDE_MEM_CLOUD_SYNC_REQUEST_TIMEOUT_MS:"90000",CLAUDE_MEM_TEAMBRAIN_URL:"",CLAUDE_MEM_TEAMBRAIN_TEAM_ID:"",CLAUDE_MEM_LLM_TIMEOUT_MS:String($s),CLAUDE_MEM_FIELD_OPTIMIZE_TIMEOUT_MS:String($s),CLAUDE_MEM_FIELD_CONDENSE_ENABLED:"true",CLAUDE_MEM_TRANSCRIPT_SEGMENTS_ENABLED:"true",CLAUDE_MEM_TRANSCRIPT_ARCHIVE_ENABLED:"true",CLAUDE_MEM_CONVERSATION_OBSERVER_ENABLED:"true",CLAUDE_MEM_FIELD_CONDENSE_MAX_THINKING_TOKENS:"",CLAUDE_MEM_FIELD_CONDENSE_MAX_REPLY_CHARS:"",CLAUDE_MEM_LLM_STREAM_IDLE_TIMEOUT_MS:"90000",CLAUDE_MEM_WORKER_HEARTBEAT_STALE_MS:"120000",CLAUDE_MEM_LOCAL_API_TOKEN:"",CLAUDE_MEM_LOCAL_API_TOKEN_REMOTE_HOST:"",CLAUDE_MEM_PRO_TRIAL_EMAIL:"",CLAUDE_MEM_PRO_TRIAL_AT:"",CLAUDE_MEM_PRO_TRIAL_STATE:"",CLAUDE_MEM_PRO_TRIAL_ENDS_AT:"",CLAUDE_MEM_ONLINE_SIGNUP_EMAIL:"",CLAUDE_MEM_ONLINE_SIGNUP_NOTE:"",CLAUDE_MEM_ONLINE_SIGNUP_AT:"",CLAUDE_MEM_ONLINE_SIGNUP_SENT:"",CLAUDE_MEM_CLAUDE_AUTO_MEMORY_DISABLED:"",CLAUDE_MEM_PRO_PLAN:"",CLAUDE_MEM_PRO_FALLBACK_AT:"",CLAUDE_MEM_PRO_FALLBACK_MESSAGE:"",CLAUDE_MEM_PRO_FALLBACK_ACTION:"",CLAUDE_MEM_PRO_FALLBACK_URL:"",CLAUDE_MEM_PRO_MEMORY_KEY:"",CLAUDE_MEM_PRO_MEMORY_BASE_URL:"",CLAUDE_MEM_PRO_MEMORY_MODEL:"",CLAUDE_MEM_WORK_VIEW_AUTO_REFRESH:"true",CLAUDE_MEM_WORK_VIEW_REFRESH_INTERVAL_MIN:"10",CLAUDE_MEM_WORK_VIEW_SHARED_STATE:"",CLAUDE_MEM_WORK_VIEW_COPY_PROVIDER:"",CLAUDE_MEM_WORK_VIEW_COPY_MODEL:"",CLAUDE_MEM_WORK_VIEW_DECISIONS_PROVIDER:"",CLAUDE_MEM_DREX_API_KEY:"",CLAUDE_MEM_DREX_MODEL:"drex-latest",CLAUDE_MEM_DREX_BASE_URL:"",CLAUDE_MEM_WORK_VIEW_AGENT:"",CLAUDE_MEM_WORK_VIEW_CLAUDE_MODEL:"",CLAUDE_MEM_WORK_VIEW_CODEX_MODEL:"",CLAUDE_MEM_WORK_VIEW_GEMINI_MODEL:"",CLAUDE_MEM_WORK_VIEW_OPENCODE_MODEL:"",CLAUDE_MEM_WORK_VIEW_API_MODEL:"",CLAUDE_MEM_WORK_VIEW_API_TIMEOUT_MS:String(Ur.timeoutMs),CLAUDE_MEM_WORK_VIEW_MAX_OUTPUT_TOKENS:String(Ur.maxOutputTokens),CLAUDE_MEM_WORK_VIEW_REVIEW_BATCH:"8",CLAUDE_MEM_CORPUS_AGENT:"",CLAUDE_MEM_API_AGENT_EXTRA_BODY:"",CLAUDE_MEM_WORK_VIEW_TEXT_LANGUAGE:"",CLAUDE_MEM_BACKUP_ENABLED:"false",CLAUDE_MEM_BACKUP_INTERVAL_HOURS:"24",CLAUDE_MEM_BACKUP_RETAIN_COUNT:"7",CLAUDE_MEM_TELEGRAM_ENABLED:"true",CLAUDE_MEM_TELEGRAM_BOT_TOKEN:"",CLAUDE_MEM_TELEGRAM_CHAT_ID:"",CLAUDE_MEM_TELEGRAM_WRAPUPS_ENABLED:"true",CLAUDE_MEM_TELEGRAM_OBSERVATION_ALERTS_ENABLED:"false",CLAUDE_MEM_TELEGRAM_WRAPUP_ROUTES:"{}",CLAUDE_MEM_TELEGRAM_TRIGGER_TYPES:"security_alert,sensitive",CLAUDE_MEM_TELEGRAM_TRIGGER_CONCEPTS:"",CLAUDE_MEM_GROK_BOT_AWARENESS_ENABLED:"false",CLAUDE_MEM_GROK_BOT_AWARENESS_AGENT_IDS:"",CLAUDE_MEM_GROK_BOT_AWARENESS_TRIGGER_TYPES:"decision,bugfix,security_alert,sensitive",CLAUDE_MEM_GROK_BOT_AWARENESS_TRIGGER_CONCEPTS:"",CLAUDE_MEM_GROK_BOT_WEBHOOK_URL:"",CLAUDE_MEM_GROK_BOT_WEBHOOK_SECRET:"",CLAUDE_MEM_NOTION_ENABLED:"false",CLAUDE_MEM_NOTION_TOKEN:"",CLAUDE_MEM_NOTION_DATABASE_ID:"",CLAUDE_MEM_NOTION_AUTO_CREATE_PROPERTIES:"true",CLAUDE_MEM_HINDSIGHT_ENABLED:"false",CLAUDE_MEM_HINDSIGHT_URL:"http://localhost:8888",CLAUDE_MEM_HINDSIGHT_API_KEY:"",CLAUDE_MEM_HINDSIGHT_BANK_ID:"claude-mem",CLAUDE_MEM_GBRAIN_ENABLED:"false",CLAUDE_MEM_GBRAIN_BIN:"gbrain",CLAUDE_MEM_GBRAIN_SLUG_PREFIX:"claude-mem",CLAUDE_MEM_GROK_BOT_INJECT_ENABLED:"true",CLAUDE_MEM_GROK_BOT_INJECT_AGENT_IDS:"*",CLAUDE_MEM_GROK_BOT_INJECT_TIER:"episode",CLAUDE_MEM_GROK_BOT_INJECT_WINDOW:"80",CLAUDE_MEM_GROK_BOT_INJECT_FALLBACK:"house",CLAUDE_MEM_GROK_BOT_INJECT_PLATFORM_SOURCE:"",CLAUDE_MEM_GROK_BOT_INJECT_PROJECTS_BY_AGENT:"",CLAUDE_MEM_GROK_BOT_INJECT_MAX_LINE_CHARS:"160",CLAUDE_MEM_GROK_BOT_INJECT_DEBOUNCE_MS:"1500",CLAUDE_MEM_GROK_BOT_INJECT_STANDING_LINE:"",CLAUDE_MEM_CCS_ALIGN_ENABLED:"true",CLAUDE_MEM_CCS_ALIGN_VIEWER_IDS:"ccs-align",CLAUDE_MEM_CCS_ALIGN_TRIGGER_TYPES:"decision,bugfix,security_alert,sensitive",CLAUDE_MEM_CCS_ALIGN_PATCH_SHADOWS:"false",CLAUDE_MEM_QUEUE_ENGINE:"sqlite",CLAUDE_MEM_REDIS_URL:"",CLAUDE_MEM_REDIS_HOST:"127.0.0.1",CLAUDE_MEM_REDIS_PORT:"6379",CLAUDE_MEM_REDIS_MODE:"external",CLAUDE_MEM_QUEUE_REDIS_PREFIX:`claude_mem_${process.env.CLAUDE_MEM_WORKER_PORT??String(Dt())}`,CLAUDE_MEM_AUTH_MODE:"api-key",CLAUDE_MEM_RUNTIME:"worker",CLAUDE_MEM_SERVER_URL:`http://127.0.0.1:${process.env.CLAUDE_MEM_SERVER_PORT??String(vt())}`,CLAUDE_MEM_SERVER_API_KEY:"",CLAUDE_MEM_SERVER_PROJECT_ID:"",CLAUDE_MEM_SERVER_BETA_URL:`http://127.0.0.1:${process.env.CLAUDE_MEM_SERVER_PORT??String(vt())}`,CLAUDE_MEM_SERVER_BETA_API_KEY:"",CLAUDE_MEM_SERVER_BETA_PROJECT_ID:"",CLAUDE_MEM_DEDUP_ENABLED:"false",CLAUDE_MEM_DEDUP_COSINE_THRESHOLD:"0.80",CLAUDE_MEM_DEDUP_IDF_VETO_DF:"10",CLAUDE_MEM_DEDUP_MIN_SHARED_TOKENS:"2",CLAUDE_MEM_DEDUP_MIN_PROJECT_DOCS:"10",CLAUDE_MEM_DEDUP_MAX_SCAN:"2000",CLAUDE_MEM_DEDUP_MAX_BACKFILL_ROWS:"50000",CLAUDE_MEM_TOOL_USES_SEARCH_ENABLED:"false",CLAUDE_MEM_TOOL_RESULT_PREVIEW_ENABLED:"false",CLAUDE_MEM_TOOL_USES_RETENTION_DAYS:"0",CLAUDE_MEM_LOG_RETENTION_DAYS:"30",CLAUDE_MEM_WORKER_AUTOSTART:"true",CLAUDE_MEM_AUTO_UPDATE:"true",CLAUDE_MEM_AUTO_UPDATE_PROMOTED_RELEASE_URL:"",CLAUDE_MEM_PROJECT_NAME_SOURCE:"path"};static getAllDefaults(){return{...this.DEFAULTS}}static defaultsForSettingsPath(e){let t={...this.DEFAULTS},r=xr(e),n=String(ks(process.env.CLAUDE_MEM_WORKER_PORT)??Dt(r)),s=process.env.CLAUDE_MEM_SERVER_PORT??String(vt(r));return t.CLAUDE_MEM_WORKER_PORT=n,t.CLAUDE_MEM_QUEUE_REDIS_PREFIX=`claude_mem_${n}`,t.CLAUDE_MEM_SERVER_URL=`http://127.0.0.1:${s}`,t.CLAUDE_MEM_SERVER_BETA_URL=`http://127.0.0.1:${s}`,t}static get(e){let t=process.env[e]??this.DEFAULTS[e];if(e==="CLAUDE_MEM_WORKER_HOST")return this.normalizeWorkerHost(t);if(e==="CLAUDE_MEM_DATA_DIR")return J(t);return t}static normalizeWorkerHost(e){return e==="localhost"?"127.0.0.1":e}static finalizeSettings(e,t,r=console.warn){let n=t?this.applyEnvOverrides(e,r):e;n.CLAUDE_MEM_WORKER_HOST=this.normalizeWorkerHost(n.CLAUDE_MEM_WORKER_HOST);let s=n.CLAUDE_MEM_DATA_DIR?.trim();if(s&&n.CLAUDE_MEM_TRANSCRIPTS_CONFIG_PATH===this.DEFAULTS.CLAUDE_MEM_TRANSCRIPTS_CONFIG_PATH)n.CLAUDE_MEM_TRANSCRIPTS_CONFIG_PATH=st(J(s),"transcript-watch.json");return n}static getInt(e){let t=this.get(e);return parseInt(t,10)}static environmentOverride(e,t=console.warn){if(process.env[e]!==void 0)return process.env[e];if(e==="CLAUDE_MEM_EMBEDDING_PROCESS_NICE")return process.env.CLAUDE_MEM_CHROMA_PROCESS_NICE;if(e==="CLAUDE_MEM_EMBEDDING_BACKFILL_PAUSE_RATIO")return process.env.CLAUDE_MEM_CHROMA_BACKFILL_PAUSE_RATIO;if(e==="CLAUDE_MEM_EMBEDDING_MAX_THREADS"){let n=process.env.CLAUDE_MEM_CHROMA_MAX_THREADS?.trim();return n&&n!=="0"?n:void 0}if(e!=="CLAUDE_MEM_SEARCH_BY_MEANING")return;if(process.env.CLAUDE_MEM_DISABLE_VECTOR_SEARCH?.trim().toLowerCase()==="true")return"false";if(process.env.CLAUDE_MEM_CHROMA_MODE?.trim().toLowerCase()==="remote")return Bs("env",t),"false";let r=process.env.CLAUDE_MEM_CHROMA_ENABLED;return r==="true"||r==="false"?r:void 0}static resetRemoteChromaWarningsForTest(){wr.clear()}static applyEnvOverrides(e,t=console.warn){let r={...e};for(let n of Object.keys(this.DEFAULTS)){let s=this.environmentOverride(n,t);if(s!==void 0)r[n]=s}return r}static loadFromFile(e,t=!0,r={}){let n=r.warn??console.warn,s=(o)=>this.finalizeSettings(o,t,n);try{let o=this.defaultsForSettingsPath(e);if(!we(e)){if(!r.readOnly)try{let _={...o};delete _.CLAUDE_MEM_SEARCH_BY_MEANING,Z(e,_,{mode:384});for(let O of Fs)ie(e,O.markerTag);ie(e,Ue),ie(e,rt),n("[SETTINGS] Created settings file with defaults:",e)}catch(_){n("[SETTINGS] Failed to create settings file, using in-memory defaults:",e,_ instanceof Error?_.message:String(_))}return s(o)}let i=Hs(e,"utf-8"),c=fr(i),a=Ne(c),d=a!==c,u=qn(c),l=d&&Object.keys(u).some((_)=>_!=="env");if(d){if(!l&&!r.readOnly)try{Z(e,a,{mode:384}),n("[SETTINGS] Migrated settings file from nested to flat schema:",e)}catch(_){n("[SETTINGS] Failed to auto-migrate settings file:",e,_ instanceof Error?_.message:String(_))}}if(a.CLAUDE_MEM_TELEGRAM_TRIGGER_TYPES===Hu){if(a={...a,CLAUDE_MEM_TELEGRAM_TRIGGER_TYPES:this.DEFAULTS.CLAUDE_MEM_TELEGRAM_TRIGGER_TYPES},!r.readOnly)try{Z(e,l?{...u,env:a}:a,{mode:384}),n("[SETTINGS] Migrated Telegram trigger types off the legacy default:",e)}catch(_){n("[SETTINGS] Failed to migrate Telegram trigger types:",e,_ instanceof Error?_.message:String(_))}}let E=Zu(a,e);if(E!==null){let _=String(a.CLAUDE_MEM_MODEL).trim();if(a={...a,CLAUDE_MEM_MODEL:E},!r.readOnly)try{Z(e,l?{...u,env:a}:a,{mode:384}),n(`[SETTINGS] Migrated Claude model off the pinned ${_} to ${E}:`,e)}catch(O){n("[SETTINGS] Failed to migrate the pinned Claude model:",e,O instanceof Error?O.message:String(O))}}if(qu(a)){let _=String(a.CLAUDE_MEM_OPENROUTER_MODEL).trim();if(a={...a,CLAUDE_MEM_OPENROUTER_MODEL:this.DEFAULTS.CLAUDE_MEM_OPENROUTER_MODEL},!r.readOnly)try{Z(e,l?{...u,env:a}:a,{mode:384}),n(`[SETTINGS] Migrated OpenRouter model off the retired default ${_} to ${this.DEFAULTS.CLAUDE_MEM_OPENROUTER_MODEL}:`,e)}catch(O){n("[SETTINGS] Failed to migrate the retired OpenRouter model:",e,O instanceof Error?O.message:String(O))}}let p=Yu(a.CLAUDE_MEM_CLOUD_SYNC_HUB_URL);if(p!==null){if(a={...a,CLAUDE_MEM_CLOUD_SYNC_HUB_URL:p},!r.readOnly)try{Z(e,l?{...u,env:a}:a,{mode:384}),n("[SETTINGS] Migrated cloud sync hub URL to",p,"from a retired hub host:",e)}catch(_){n("[SETTINGS] Failed to migrate cloud sync hub URL:",e,_ instanceof Error?_.message:String(_))}}for(let _ of Fs){if(we(nt(e,_.markerTag)))continue;if(a[_.key]!==_.legacy){if(!r.readOnly)ie(e,_.markerTag);continue}if(r.readOnly&&_.applyOnlyWhenSaved)continue;let O=a;if(a={...a,[_.key]:this.DEFAULTS[_.key]},!r.readOnly)try{Z(e,l?{...u,env:a}:a,{mode:384}),ie(e,_.markerTag),n(`[SETTINGS] Migrated ${_.key} off the old ${_.legacy}${_.unit} default to ${this.DEFAULTS[_.key]}${_.unit}:`,e)}catch(f){if(_.applyOnlyWhenSaved)a=O;let A=`${_.key}\x00${e}`;if(!Mt.has(A))Mt.add(A),n(_.applyOnlyWhenSaved?`[SETTINGS] Failed to migrate ${_.key}; keeping the saved ${_.legacy} (reported once per process):`:`[SETTINGS] Failed to migrate ${_.key}; using the new default in memory (reported once per process):`,e,f instanceof Error?f.message:String(f))}}let h=tt(a.CLAUDE_MEM_DISABLE_VECTOR_SEARCH),T=tt(a.CLAUDE_MEM_CHROMA_MODE),S=typeof h==="string"&&h.trim().toLowerCase()==="true",g=typeof T==="string"&&T.trim().toLowerCase()==="remote",C=tt(a.CLAUDE_MEM_CHROMA_ENABLED)==="false",k=a.CLAUDE_MEM_SEARCH_BY_MEANING!==void 0;if(!k&&g)Bs(e,n);if(a.CLAUDE_MEM_EMBEDDING_PROCESS_NICE===void 0&&a.CLAUDE_MEM_CHROMA_PROCESS_NICE!==void 0)a={...a,CLAUDE_MEM_EMBEDDING_PROCESS_NICE:a.CLAUDE_MEM_CHROMA_PROCESS_NICE};if(a.CLAUDE_MEM_EMBEDDING_BACKFILL_PAUSE_RATIO===void 0&&a.CLAUDE_MEM_CHROMA_BACKFILL_PAUSE_RATIO!==void 0)a={...a,CLAUDE_MEM_EMBEDDING_BACKFILL_PAUSE_RATIO:a.CLAUDE_MEM_CHROMA_BACKFILL_PAUSE_RATIO};let L=tt(a.CLAUDE_MEM_CHROMA_MAX_THREADS),D=typeof L==="number"&&Number.isFinite(L)?String(L):typeof L==="string"?L.trim():"";if(a.CLAUDE_MEM_EMBEDDING_MAX_THREADS===void 0&&D&&D!=="0")a={...a,CLAUDE_MEM_EMBEDDING_MAX_THREADS:D};if(!k&&(S||g)){if(a={...a,CLAUDE_MEM_SEARCH_BY_MEANING:"false"},!r.readOnly&&!we(nt(e,Ue)))try{Z(e,l?{...u,env:a}:a,{mode:384}),ie(e,Ue)}catch(_){n("[SETTINGS] Failed to save the keyword-only search setting:",e,_ instanceof Error?_.message:String(_))}}else if(!we(nt(e,Ue))){if(!k&&C){if(a={...a,CLAUDE_MEM_SEARCH_BY_MEANING:"false"},!r.readOnly)try{Z(e,l?{...u,env:a}:a,{mode:384}),ie(e,Ue)}catch(_){n("[SETTINGS] Failed to save the keyword-only search setting:",e,_ instanceof Error?_.message:String(_))}}else if(!r.readOnly)ie(e,Ue)}if(!we(nt(e,rt))){let _=a.CLAUDE_MEM_SEARCH_MAX_DISTANCE;if(typeof _==="number"||typeof _==="string"&&_.trim()!==""){if(a={...a,CLAUDE_MEM_SEARCH_MAX_DISTANCE:o.CLAUDE_MEM_SEARCH_MAX_DISTANCE},!r.readOnly)try{Z(e,l?{...u,env:a}:a,{mode:384}),ie(e,rt),n("[SETTINGS] Reset the Chroma CLAUDE_MEM_SEARCH_MAX_DISTANCE cutoff. Set it again using cosine distance:",e)}catch(f){let A=`${rt}\x00${e}`;if(!Mt.has(A))Mt.add(A),n("[SETTINGS] Could not save the cosine-distance migration. The old Chroma cutoff is disabled in memory:",e,f instanceof Error?f.message:String(f))}}else if(!r.readOnly)ie(e,rt)}let b={...o};for(let _ of Object.keys(o))if(a[_]!==void 0)b[_]=tt(a[_]);return s(b)}catch(o){n("[SETTINGS] Failed to load settings, using defaults:",e,o instanceof Error?o.message:String(o));let i=this.defaultsForSettingsPath(e);return s(i)}}}var ct=String.raw`[A-Za-z0-9_.\-+/=~@#$%^*!?]`,pe=`(?=${ct}{8})${ct}*[A-Za-z]${ct}*`,Q=String.raw`(?:\\{0,3}["'])?`,P=String.raw`\s{0,8}`;function kr(e){return new RegExp(`${e}${pe}`,"gi")}function js(e){let t=e.replace(/\\.|[a-z]/g,(r)=>r.length===1?`[${r}${r.toUpperCase()}]`:r);return String.raw`(?:^|\/\/|@|[^\w.\/@%-])${t}`}function xt(e){return`(?<=${e}${Q}${P}[=:]${P}${Q})`}var Ut=String.raw`(?:token|secret|api_key)`,wt=String.raw`\\{0,3}["']`,Pr=String.raw`(?<!\\)"`,ed=String.raw`(?:^|[\s?&]|\\[nrt]|${Pr})`,td=String.raw`(?:^|\n|\\n|${Pr})[ \t]{0,8}(?:-[ \t]{1,8})?`,rd=String.raw`(?:${wt})?[ \t]{0,8}(?:$|\r?\n|\\{1,3}[rn]|#|${Pr})`,nd=new RegExp([`${xt(String.raw`\b\w*_${Ut}`)}${pe}`,`(?<=${wt}${Ut}${wt}${P}:${P}${wt})${pe}`,`(?<=${ed}${Ut}=${Q})${pe}(?!\\(|${ct})`,String.raw`(?<=--(?:[a-z0-9]+[-_])*(?:token|secret|api[-_]key)(?:=|[ \t]{1,8})${Q})${pe}`,`(?<=${td}${Ut}:[ \\t]{1,8}${Q})${pe}(?=${rd})`].join("|"),"gi"),sd=String.raw`(?:(?<=\\[nrt])|\b)`;function od(e){let t=e.regex.source.replace(/(^|\||\(\?:)\\b/g,`$1${sd}`);return{...e,regex:new RegExp(t,e.regex.flags)}}var id=String.raw`[^\\\n\r"'\`<]`,ad=/cookie/i,cd=/aws_secret_access_key|secretaccesskey/i,ud=/aws_session_token|sessiontoken/i,dd=/gh[oprsu]_|github_pat_/,ld=/hooks\.slack\.com/i,_d=/discord(?:app)?\.com/i,Ed=/passw|_pwd/i,pd=/token|secret|api[_-]key/i,Ws=/authorization/i,md=/bearer/i,fd=/basic/i,Vs={cookie_header:(e)=>ad.test(e),url_credentials:(e)=>e.includes("://")&&e.includes("@"),aws_access_key:(e)=>e.includes("AKIA")||e.includes("ASIA"),aws_secret_key:(e)=>cd.test(e),aws_session_token:(e)=>ud.test(e),github_pat:(e)=>e.includes("_")&&dd.test(e),openai_key:(e)=>e.includes("sk-"),anthropic_key:(e)=>e.includes("sk-ant-"),slack_token:(e)=>e.includes("xox")||e.includes("xapp-"),jwt:(e)=>e.includes("eyJ"),private_key_pem:(e)=>e.includes("PRIVATE KEY"),stripe_key:(e)=>e.includes("_live_")||e.includes("_test_")||e.includes("whsec_"),google_api_key:(e)=>e.includes("AIza"),google_oauth_token:(e)=>e.includes("ya29."),gitlab_token:(e)=>e.includes("glpat-")||e.includes("gldt-")||e.includes("glrt-"),huggingface_token:(e)=>e.includes("hf_"),npm_token:(e)=>e.includes("npm_"),docker_pat:(e)=>e.includes("dckr_pat_"),linear_key:(e)=>e.includes("lin_api_"),notion_token:(e)=>e.includes("ntn_")||e.includes("secret_"),sendgrid_key:(e)=>e.includes("SG."),digitalocean_token:(e)=>e.includes("_v1_"),shopify_token:(e)=>e.includes("shp")&&e.includes("_"),pypi_token:(e)=>e.includes("pypi-AgE"),databricks_token:(e)=>e.includes("dapi"),vault_token:(e)=>e.includes("hvs.")||e.includes("hvb."),nvidia_nim_key:(e)=>e.includes("nvapi-"),runcrate_key:(e)=>e.includes("rc_live_"),groq_key:(e)=>e.includes("gsk_"),xai_key:(e)=>e.includes("xai-"),perplexity_key:(e)=>e.includes("pplx-"),supabase_token:(e)=>e.includes("sbp_"),sentry_token:(e)=>e.includes("sntry"),grafana_token:(e)=>e.includes("glsa_")||e.includes("glc_"),postman_key:(e)=>e.includes("PMAK-"),pulumi_token:(e)=>e.includes("pul-"),doppler_token:(e)=>e.includes("dp.pt."),heroku_key:(e)=>e.includes("HRKU-AA"),atlassian_token:(e)=>e.includes("ATATT3"),slack_webhook:(e)=>ld.test(e),discord_webhook:(e)=>_d.test(e),claude_mem_key:(e)=>e.includes("cmem_")||e.includes("cm_pro_"),generic_password:(e)=>Ed.test(e),generic_token:(e)=>pd.test(e),bearer_token:(e)=>Ws.test(e)&&md.test(e),basic_auth:(e)=>Ws.test(e)&&fd.test(e)},hd=[{name:"cookie_header",regex:new RegExp(`(?<=(?:\\b(?:set-)?cookie)${Q}${P}[=:]${P}(?:\\[${P})?${Q})(?![ \\t])${id}{4,}`,"gi")},{name:"url_credentials",regex:/(?<=\b[a-z][a-z0-9+.-]*:\/\/[^\s:\/@'"<>]*:)(?![${<])[^\s\/@'"<>]+(?=@)/gi},{name:"aws_access_key",regex:/(?:AKIA|ASIA)[0-9A-Z]{16}/g},{name:"aws_secret_key",regex:new RegExp(`${xt(String.raw`(?:aws_secret_access_key|\bSecretAccessKey)`)}[A-Za-z0-9/+=]{40}`,"gi")},{name:"aws_session_token",regex:new RegExp(`${xt(String.raw`\b(?:aws_session_token|SessionToken)`)}[A-Za-z0-9/+=]{100,}`,"gi")},{name:"github_pat",regex:/\bgh[oprsu]_[A-Za-z0-9]{36}\b|\bgithub_pat_[A-Za-z0-9_]{82}\b/g},{name:"openai_key",regex:/\bsk-(?!ant-)[A-Za-z0-9_-]{20,}(?!\w)/g},{name:"anthropic_key",regex:/\bsk-ant-[A-Za-z0-9_-]{20,}(?!\w)/g},{name:"slack_token",regex:/\b(?:xox[abeprs]|xapp)-[A-Za-z0-9-]{10,}(?!\w)/g},{name:"jwt",regex:/\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+(?!\w)/g},{name:"private_key_pem",regex:/-----BEGIN (?:RSA |DSA |EC |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY(?: BLOCK)?-----[\s\S]*?-----END (?:RSA |DSA |EC |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY(?: BLOCK)?-----/g},{name:"stripe_key",regex:/\b(?:(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{24,}|whsec_[A-Za-z0-9]{32,})\b/g},{name:"google_api_key",regex:/\bAIza[0-9A-Za-z_-]{35}(?!\w)/g},{name:"google_oauth_token",regex:/\bya29\.(?:c\.)?[0-9A-Za-z_-]{20,}(?!\w)/g},{name:"gitlab_token",regex:/\bgl(?:pat|dt|rt)-[A-Za-z0-9_-]{20,}(?:\.[A-Za-z0-9_-]+)*(?!\w)/g},{name:"huggingface_token",regex:/\bhf_[A-Za-z0-9]{30,}\b/g},{name:"npm_token",regex:/\bnpm_[A-Za-z0-9]{36}\b/g},{name:"docker_pat",regex:/\bdckr_pat_[A-Za-z0-9_-]{27,}(?!\w)/g},{name:"linear_key",regex:/\blin_api_[A-Za-z0-9]{40}(?!\w)/g},{name:"notion_token",regex:/\b(?:ntn_[A-Za-z0-9]{46}|secret_[A-Za-z0-9]{43})(?!\w)/g},{name:"sendgrid_key",regex:/\bSG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}(?![\w-])/g},{name:"digitalocean_token",regex:/\bdo[opr]_v1_[a-f0-9]{64}\b/g},{name:"shopify_token",regex:/\bshp(?:at|ca|pa|ss)_[a-fA-F0-9]{32}\b/g},{name:"pypi_token",regex:/\bpypi-AgE[A-Za-z0-9_-]{50,}(?!\w)/g},{name:"databricks_token",regex:/\bdapi[a-f0-9]{32}(?:-\d)?(?!\w)/g},{name:"vault_token",regex:/\b(?:hvs\.[\w-]{90,120}|hvb\.[\w-]{138,300})(?![\w-])/g},{name:"nvidia_nim_key",regex:/\bnvapi-[A-Za-z0-9_-]{32,}(?!\w)/g},{name:"runcrate_key",regex:/\brc_live_[A-Za-z0-9_-]{24,}(?!\w)/g},{name:"groq_key",regex:/\bgsk_[A-Za-z0-9]{52}(?!\w)/g},{name:"xai_key",regex:/\bxai-[A-Za-z0-9_]{80}(?!\w)/g},{name:"perplexity_key",regex:/\bpplx-[A-Za-z0-9]{48}(?!\w)/g},{name:"supabase_token",regex:/\bsbp_[a-f0-9]{40}(?!\w)/g},{name:"sentry_token",regex:/\b(?:sntryu_[a-f0-9]{64}(?!\w)|sntrys_[A-Za-z0-9+\/]{20,}={0,2}_[A-Za-z0-9+\/]{43}(?![\w+\/]))/g},{name:"grafana_token",regex:/\b(?:glsa_[A-Za-z0-9]{32}_[A-Fa-f0-9]{8}(?!\w)|glc_[A-Za-z0-9+\/]{32,400}={0,2}(?![\w+\/=]))/g},{name:"postman_key",regex:/\bPMAK-[a-f0-9]{24}-[a-f0-9]{34}(?!\w)/g},{name:"pulumi_token",regex:/\bpul-[a-f0-9]{40}(?!\w)/g},{name:"doppler_token",regex:/\bdp\.pt\.[A-Za-z0-9]{43}(?!\w)/g},{name:"heroku_key",regex:/\bHRKU-AA[0-9A-Za-z_-]{58}(?![\w-])/g},{name:"atlassian_token",regex:/\bATATT3[A-Za-z0-9_=-]{186}(?![\w=-])/g},{name:"slack_webhook",regex:new RegExp(String.raw`(?<=${js(String.raw`hooks\.slack\.com`)}\/(?:services|workflows|triggers)\/T[A-Z0-9]+\/[A-Z0-9]+\/(?:[0-9]+\/)?)[A-Za-z0-9]{20,}(?!\w)`,"g")},{name:"discord_webhook",regex:new RegExp(String.raw`(?<=${js(String.raw`(?:(?:ptb|canary)\.)?discord(?:app)?\.com`)}\/api\/(?:v\d+\/)?webhooks\/[0-9]{17,20}\/)[A-Za-z0-9_-]{60,}(?![\w-])`,"g")},{name:"claude_mem_key",regex:/\bcmem_[A-Za-z0-9_-]{32,}|\bcm_pro_[A-Za-z0-9_-]{8,}/g}].map(od),Td=[{name:"generic_password",regex:kr(xt(String.raw`\b(?:\w*_?(?:password|passwd)|\w+_pwd)`))},{name:"generic_token",regex:nd},{name:"bearer_token",regex:kr(`(?<=\\bAuthorization${Q}${P}:${P}${Q}Bearer${P})`)},{name:"basic_auth",regex:kr(`(?<=\\bAuthorization${Q}${P}:${P}${Q}Basic${P})`)}],gd=hd.map((e)=>({...e,prefilter:Vs[e.name]})),Sd=Td.map((e)=>({...e,prefilter:Vs[e.name]})),Ad=1048576,Rd="<redacted type='oversize'/>",Gs=new Map,zs=new Set;function Zs(e,t){if(zs.has(e))return;zs.add(e),t()}function Nd(e,t){let r=Gs.get(t);if(r!==void 0)return r;let n=null;try{n=new RegExp(t,"g")}catch(s){Zs(`invalid\x00${t}`,()=>m.warn("REDACT",`custom pattern "${e}" is not a valid regex, so nothing is being redacted for it`,{name:e},s instanceof Error?s:Error(String(s))))}return Gs.set(t,n),n}function me(e,t){if(!t.enabled||e.length===0)return{redacted:e,counts:{},oversize:!1};if(e.length>Ad)return m.warn("REDACT","field exceeds the 1M-char redaction cap; replaced by an oversize marker",void 0,{inputLength:e.length}),{redacted:Rd,counts:{oversize:1},oversize:!0};let r=t.disabledBuiltinPatterns&&t.disabledBuiltinPatterns.length>0?new Set(t.disabledBuiltinPatterns):null,n={},s=e,o=(i)=>{for(let c=0;c<i.length;c++){let a=i[c];if(r?.has(a.name))continue;if(a.prefilter&&!a.prefilter(s))continue;a.regex.lastIndex=0,s=s.replace(a.regex,()=>(n[a.name]=(n[a.name]??0)+1,`<redacted type='${a.name}'/>`))}};if(t.customPatterns&&t.customPatterns.length>0)for(let i of t.customPatterns){if(!i.name||i.name.length===0){Zs(`nameless\x00${i.regex}`,()=>m.warn("REDACT","custom pattern has no name, so nothing is being redacted for it",void 0,{pattern:i}));continue}let c=Nd(i.name,i.regex);if(!c||r?.has(i.name))continue;c.lastIndex=0,s=s.replace(c,()=>(n[i.name]=(n[i.name]??0)+1,`<redacted type='${i.name}'/>`))}if(o(gd),t.genericEnabled)o(Sd);if(t.logMatches&&Object.keys(n).length>0)m.debug("REDACT","patterns matched",void 0,{counts:n});return{redacted:s,counts:n,oversize:!1}}function Od(e){let t=e;if(typeof e==="string"){if(e.trim()==="")return[];try{t=JSON.parse(e)}catch(r){return m.warn("REDACT","failed to parse CLAUDE_MEM_REDACT_CUSTOM_PATTERNS as JSON",void 0,r instanceof Error?r:Error(String(r))),[]}}if(!Array.isArray(t))return m.warn("REDACT","CLAUDE_MEM_REDACT_CUSTOM_PATTERNS is not a JSON array, ignoring"),[];return t.filter((r)=>r&&typeof r.name==="string"&&typeof r.regex==="string")}function $r(e){return{enabled:e.CLAUDE_MEM_REDACT_ENABLED==="true",disabledBuiltinPatterns:(e.CLAUDE_MEM_REDACT_DISABLED_BUILTINS??"").split(",").map((t)=>t.trim()).filter(Boolean),customPatterns:Od(e.CLAUDE_MEM_REDACT_CUSTOM_PATTERNS??"[]"),logMatches:e.CLAUDE_MEM_REDACT_LOG_MATCHES==="true",genericEnabled:e.CLAUDE_MEM_REDACT_GENERIC_ENABLED==="true"}}var it=null,Xs=0,bd=5000,at=null,Ks=!1,Id={enabled:!0,disabledBuiltinPatterns:[],customPatterns:[],logMatches:!1},Ld=/"CLAUDE_MEM_REDACT_ENABLED"\s*:\s*"true"/;function Cd(e){if(!Ju(e))return null;try{return Qu(e,"utf-8")}catch{return""}}function yd(e){if(e===null)return!1;try{let t=JSON.parse(Ke(e));return t===null||typeof t!=="object"||Array.isArray(t)}catch{return!0}}function Dd(e,t,r){if(process.env.CLAUDE_MEM_REDACT_ENABLED==="false")return r;if(!(at?.enabled===!0||Ld.test(t)))return r;if(!Ks)Ks=!0,m.warn("REDACT","settings.json could not be read; secret redaction stays on until it is repaired",{settingsPath:e,using:at?.enabled?"the last configuration that loaded":"the built-in patterns"});return at?.enabled?at:Id}function ut(e=Ct){let t=Date.now();if(it&&t-Xs<bd)return it;let r=ot.loadFromFile(e),n=$r(r),s=n.enabled?null:Cd(e);if(yd(s))it=Dd(e,s,n);else it=n,at=n;return Xs=t,it}var vd=/(?:password|passwd)$|\w_pwd$/i,Md=/(?:^|_)(?:secret|token|api_key)$/i,Ud=new RegExp(`^${ct}{8,}$`);function wd(e,t,r){if(!r.genericEnabled)return null;let n=vd.test(e)?"generic_password":Md.test(e)?"generic_token":null;if(!n)return null;if(r.disabledBuiltinPatterns?.includes(n))return null;if(!Ud.test(t)||!/[A-Za-z]/.test(t))return null;return`<redacted type='${n}'/>`}var qs=/^(?:proxy-)?authorization$/i,xd=new RegExp(`^(${P}Bearer${P})${pe}`,"i");function kd(e,t,r){if(!r.genericEnabled||r.disabledBuiltinPatterns?.includes("bearer_token"))return null;if(!qs.test(e))return null;let n=xd.exec(t);return n?`${n[1]}<redacted type='bearer_token'/>${t.slice(n[0].length)}`:null}var Pd=new RegExp(`^(${P}Basic${P})${pe}`,"i");function $d(e,t,r){if(!r.genericEnabled||r.disabledBuiltinPatterns?.includes("basic_auth"))return null;if(!qs.test(e))return null;let n=Pd.exec(t);return n?`${n[1]}<redacted type='basic_auth'/>${t.slice(n[0].length)}`:null}var Fd=/^(?:aws_session_token|SessionToken)$/i,Bd=/^[A-Za-z0-9/+=]{100,}$/;function Hd(e,t,r){if(r.disabledBuiltinPatterns?.includes("aws_session_token"))return null;if(!Fd.test(e)||!Bd.test(t))return null;return"<redacted type='aws_session_token'/>"}var jd=/^(?:aws_secret_access_key|SecretAccessKey)$/i,Wd=/^[A-Za-z0-9/+=]{40}$/;function Gd(e,t,r){if(r.disabledBuiltinPatterns?.includes("aws_secret_key"))return null;if(!jd.test(e)||!Wd.test(t))return null;return"<redacted type='aws_secret_key'/>"}var Ys=/^(?:set-)?cookie$/i;function zd(e,t,r){if(r.disabledBuiltinPatterns?.includes("cookie_header"))return null;if(!Ys.test(e)||t.trim().length<4)return null;return"<redacted type='cookie_header'/>"}function Js(e,t=ut()){if(!t.enabled)return e;let r=(n,s)=>{if(typeof n==="string"){let o=s===void 0?null:zd(s,n,t);if(o)return o;let i=me(n,t);if(s===void 0||Object.keys(i.counts).length>0)return i.redacted;return Hd(s,n,t)??Gd(s,n,t)??kd(s,n,t)??$d(s,n,t)??wd(s,n,t)??i.redacted}if(Array.isArray(n))return n.map((o)=>r(o,s!==void 0&&Ys.test(s)?s:void 0));if(n!==null&&typeof n==="object")return Object.fromEntries(Object.entries(n).map(([o,i])=>[o,r(i,o)]));return n};return r(e)}var Xd=1048576,Fr="<redacted type='diagnostic_budget'/>";function Qs(e,t=ut()){if(!t.enabled)return e;let r=50000,n=(o,i=[])=>{if(!i.length)return me(o,t).redacted;for(let c of i){let a=Js({[c]:o},t)[c];if(a!==o)return a}return o},s=(o,i,c=[])=>{if(i>32||--r<0)return Fr;if(typeof o==="string"){if(o.length>Xd)return me(o,t).redacted;try{let a=JSON.parse(o);if(a!==null&&(typeof a==="object"||typeof a==="string")){let d=s(a,i+1,c),u=JSON.stringify(d);if(u!==JSON.stringify(a))return u}}catch{}return n(o,c)}if(Array.isArray(o))return o.length>r?Fr:o.map((a)=>s(a,i+1,c));if(o&&typeof o==="object"){let a=Object.entries(o);if(a.length>r)return Fr;return Object.fromEntries(a.map(([d,u])=>[n(d,c),s(u,i+1,[d,...c])]))}return o};return s(e,0)}var Pm=Object.freeze({maxImagesPerEvent:4,maxSourceBytes:3145728,maxCanonicalBytes:3145728,maxEncodedCanonicalBytes:1048576,maxPixels:24000000,maxDimension:8192,conversionTimeoutSeconds:5,maxConcurrentConversions:1,maxDerivativeBytes:262144,maxDerivativeDimension:1536,maxInlineEncodedBytes:4194304,maxObservationRefs:32,maxLabelChars:64,maxManifestBytes:8192,maxProvenanceBytes:8192,maxSourceLocatorChars:4096,maxGatewayImageBytes:1048576,maxUploadBodyBytes:3211264,ownerQuotaBytes:26843545600});var Br=128;var eo=4096;var Kd=new Set(["set_title","set_prompt_session","remap_project"]),Vd=/^(?:0|[1-9][0-9]*)$/,to=18446744073709551615n;function F(e){let t=Qs(e);throw m.debug("CLOUD_SYNC","Rejected invalid canonical content",{reason:t}),Error(`canonical content: ${t}`)}function lt(e,t={}){if(typeof e!=="string"||!Vd.test(e))return F("decimal values must be unsigned base-10 strings without leading zeroes");if(BigInt(e)>to)F("decimal value exceeds uint64");if(t.positive&&e==="0")F("decimal value must be positive");return e}function Pt(e){let t=lt(e);if(BigInt(t)===to)F("uint64 sequence overflow");return(BigInt(t)+1n).toString(10)}function Zd(e){if(e===null||typeof e!=="object"||Array.isArray(e))F("mutation must be an object");let t=e;if(typeof t.op!=="string"||!Kd.has(t.op))F("unsupported mutation op");if(t.op==="set_title"){let o=dt(t,["fields","op","target"],"set_title"),i=kt(o.target,["content_session_id","memory_session_id","platform_source"],"set_title.target");if(i.memory_session_id===void 0&&i.content_session_id===void 0)F("set_title target requires a session identifier");for(let a of["memory_session_id","content_session_id","platform_source"])if(i[a]!==void 0)fe(i[a],a);let c=dt(o.fields,["custom_title"],"set_title.fields");fe(c.custom_title,"custom_title");return}if(t.op==="set_prompt_session"){let o=dt(t,["fields","op","target"],"set_prompt_session"),i=dt(o.target,["origin_device_id","origin_local_id"],"set_prompt_session.target");qd(i.origin_device_id),lt(i.origin_local_id);let c=kt(o.fields,["content_session_id","memory_session_id","platform_source","project"],"set_prompt_session.fields");fe(c.memory_session_id,"memory_session_id");for(let a of["content_session_id","platform_source","project"])if(c[a]!==void 0)fe(c[a],a);return}let r=dt(t,["fields","op","where"],"remap_project"),n=kt(r.where,["memory_session_id","merged_into_project_is_null","project"],"remap_project.where");if(n.project!==void 0)fe(n.project,"project");if(n.memory_session_id!==void 0)fe(n.memory_session_id,"memory_session_id");if(n.merged_into_project_is_null!==void 0&&n.merged_into_project_is_null!==!0)F("merged_into_project_is_null may only be true");if(Object.keys(n).length===0)F("remap_project where is empty");let s=kt(r.fields,["merged_into_project","project"],"remap_project.fields");if(s.project!==void 0)fe(s.project,"project");if(s.merged_into_project!==void 0)fe(s.merged_into_project,"merged_into_project");if(Object.keys(s).length===0)F("remap_project fields are empty")}function Hr(e){Zd(e)}function qd(e){if(typeof e!=="string"||e.length===0||Buffer.byteLength(e,"utf8")>Br)return F(`origin_device_id must be a non-empty string of at most ${Br} UTF-8 bytes`);return e}function fe(e,t){if(typeof e!=="string"||e.length===0||e.trim().length===0||Buffer.byteLength(e,"utf8")>eo)return F(`${t} must be a non-blank string of at most ${eo} UTF-8 bytes`);return e}function dt(e,t,r){if(e===null||typeof e!=="object"||Array.isArray(e))return F(`${r} must be an object`);let n=e,s=Object.keys(n).sort(),o=[...t].sort();if(s.length!==o.length||s.some((i,c)=>i!==o[c]))F(`${r} must contain exactly: ${o.join(", ")}`);return n}function kt(e,t,r){if(e===null||typeof e!=="object"||Array.isArray(e))return F(`${r} must be an object`);let n=e,s=new Set(t),o=Object.keys(n).find((i)=>!s.has(i));if(o)F(`${r} contains unknown field ${o}`);return n}var ro=(e)=>typeof e==="string"&&/^__my_work_v\d+:/.test(e),jr=(e)=>`(COALESCE(${e}, '') GLOB '__my_work_v[0-9]*:*'
  AND substr(${e}, 12, instr(substr(${e}, 12), ':') - 1) NOT GLOB '*[^0-9]*')`;var Ym=Symbol("verified-redaction-reference"),Jm=Symbol("verified-review-card");function no(e,t){let r=(o)=>o.replace(/[A-Z]/g,(i)=>i.toLowerCase()),n=new Set(t.map(r)),s=t.at(-1);return e.map((o)=>s&&n.has(r(o.project))?{...o,scope_project:s}:o)}function so(e){e.run(`
    CREATE TABLE IF NOT EXISTS work_state_entries (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      project TEXT NOT NULL,
      list_name TEXT NOT NULL,
      fields TEXT NOT NULL,
      created_at TEXT NOT NULL,
      created_at_epoch INTEGER NOT NULL
    )
  `),e.run("CREATE INDEX IF NOT EXISTS idx_work_state_entries_project ON work_state_entries(project COLLATE NOCASE, list_name, id)"),Jd(e)}function Jd(e){let t=new Set(e.query("PRAGMA table_info(work_state_entries)").all().map((r)=>r.name));if(!t.has("synced_at"))e.run("ALTER TABLE work_state_entries ADD COLUMN synced_at INTEGER");if(!t.has("origin_device_id"))e.run("ALTER TABLE work_state_entries ADD COLUMN origin_device_id TEXT");if(!t.has("origin_local_id"))e.run("ALTER TABLE work_state_entries ADD COLUMN origin_local_id TEXT");if(!t.has("sync_rev"))e.run("ALTER TABLE work_state_entries ADD COLUMN sync_rev TEXT NOT NULL DEFAULT '1'");e.run("CREATE INDEX IF NOT EXISTS idx_work_state_entries_unsynced ON work_state_entries(id) WHERE synced_at IS NULL"),e.run(`
    CREATE UNIQUE INDEX IF NOT EXISTS ux_work_state_entries_origin
    ON work_state_entries(origin_device_id, origin_local_id)
    WHERE origin_device_id IS NOT NULL
  `)}function oo(e,t){let r=t.createdAtEpoch??Date.now(),n=e.prepare(`
    INSERT INTO work_state_entries (project, list_name, fields, created_at, created_at_epoch)
    VALUES (?, ?, ?, ?, ?)
  `).run(t.project,t.listName,JSON.stringify(t.fields),new Date(r).toISOString(),r),s=Number(n.lastInsertRowid);return m.debug("DB","Work state entry appended",{id:s,project:t.project,listName:t.listName}),s}function io(e,t,r,n=""){if(t.length===0||ro(r))return[];let s=t.map(()=>"?").join(", "),o=r===void 0?"":" AND list_name = ?",i=e.prepare(`
    SELECT id, project, list_name, fields, created_at_epoch
    FROM work_state_entries
    WHERE project COLLATE NOCASE IN (${s})${o}
      AND NOT (
        list_name GLOB '__my_work_v[0-9]*:*'
        AND substr(list_name, 12, instr(substr(list_name, 12), ':') - 1) NOT GLOB '*[^0-9]*'
      )
    ORDER BY created_at_epoch, COALESCE(origin_device_id, ?), COALESCE(CAST(origin_local_id AS INTEGER), id)
  `);try{return i.all(...t,...r===void 0?[]:[r],n).map((a)=>({...a,fields:JSON.parse(a.fields)}))}finally{i.finalize()}}import{createHash as Qd}from"crypto";function _t(e){let t=(e??"").normalize("NFC").toLowerCase().replace(/[^\p{L}\p{N}\p{M}\s]/gu," ").replace(/\s+/g," ").trim();return/[\p{L}\p{N}]/u.test(t)?t:""}function Wr(e,t){let r=_t(e);if(!r||r!==_t(t))return!1;let n=(s)=>((s??"").normalize("NFC").toLowerCase().trim().replace(/^__([\s\S]*\s[\s\S]*)__$/u,"$1").match(/!==?|[\p{L}\p{N}\p{M}._/\\:@#=<>+~-]+/gu)??[]).map((o)=>/^(?:\.+)$|[/\\]\.+$/u.test(o)?o:o.replace(/\.+$/u,"")).filter((o)=>/^(?:\.+|[<>=]+|!==?)$/u.test(o)||/[/\\]/.test(o)||/[\p{L}\p{N}]/u.test(o)&&(/[._@#=<>+~]/.test(o)||/[\p{L}\p{N}\p{M}]:+[\p{L}\p{N}\p{M}]/u.test(o)||/^[a-z]:$/u.test(o)));return JSON.stringify(n(e))===JSON.stringify(n(t))}function xe(e){return(e??"").toLowerCase().trim().split(/\s+/).filter(Boolean)}var ao=!1;function ue(e,...t){if(typeof e.iterate==="function")return e.iterate(...t);if(!ao)ao=!0,m.warn("DB","bun:sqlite lacks Statement.iterate(); falling back to .all()",{bunVersion:typeof Bun<"u"?Bun.version:"unknown",requiredBunVersion:">=1.1.31",impact:"rows are materialized in memory; upgrade Bun to restore streaming"});return e.all(...t)}function he(e){return e<1000000000000?e*1000:e}function Gr(e,t){return Math.log(1+t/(e+0.5))}function co(e,t){return(r)=>Gr(e(r),t)}function ke(e,t){return Boolean(e)&&Boolean(t)}function Et(e,t,r,n=!1){let s=_t(r);if(s==="")return null;let o=I(t),i=n?"subagent":"main";return Qd("sha256").update(`${e}\x00${o}\x00${i}\x00${s}`).digest("hex").slice(0,32)}function uo(e,t,r,n){if(r===null)return null;let s=e.prepare(`SELECT id, title, occurrence_count, created_at_epoch FROM observations WHERE project = ? AND title_norm_key = ? ORDER BY ${z("created_at_epoch")} ASC, id ASC`);try{for(let o of ue(s,t,r)){let i=o;if(Wr(n,i.title))return{id:i.id,occurrence_count:i.occurrence_count,created_at_epoch:i.created_at_epoch}}return null}finally{s.finalize()}}function lo(e,t,r){let n=[...new Set(xe(r))],s=e.prepare("INSERT INTO token_df (project, token, df) VALUES (?, ?, 1) ON CONFLICT(project, token) DO UPDATE SET df = df + 1");for(let o of n)s.run(t,o);e.prepare("INSERT INTO dedup_meta (project, doc_count) VALUES (?, 1) ON CONFLICT(project) DO UPDATE SET doc_count = doc_count + 1").run(t)}function _o(e,t){return Gr(e+1,t)}function $t(e,t,r,n){let s=_t(e),o=new Map,i=[];for(let u of n){if(o.has(u))continue;let l=t(u);o.set(u,l),i.push(u)}let c=new Float64Array(i.length),a=0,d=[];for(let u=0;u<i.length;u++){let l=i[u],E=o.get(l);if(c[u]=E,a+=E*E,E>r)d.push(l)}return{raw:e,norm:s,tokens:i,weights:c,tokenMap:o,normSq:a,vetoTokens:d}}function Eo(e,t,r){if(e.norm!==""&&e.norm===t.norm&&Wr(e.raw,t.raw))return{tier:"exact",method:"exact",score:1};let n=r.minSharedTokens??2,s=e.tokens,o=t.tokenMap;if(s.length<n||o.size<n)return{tier:"none",method:"none",score:0};let i=e.vetoTokens;for(let p=0;p<i.length;p++)if(!o.has(i[p]))return{tier:"none",method:"none",score:0};let c=e.tokenMap,a=t.vetoTokens;for(let p=0;p<a.length;p++)if(!c.has(a[p]))return{tier:"none",method:"none",score:0};let d=e.weights,u=0,l=0;for(let p=0;p<s.length;p++){let h=o.get(s[p]);if(h!==void 0)u++,l+=d[p]*h}if(u<n)return{tier:"none",method:"none",score:0};let E=e.normSq===0||t.normSq===0?0:l/Math.sqrt(e.normSq*t.normSq);if(E>=r.cosineThreshold)return{tier:"candidate",method:"idf_cosine",score:E};return{tier:"none",method:"none",score:0}}function po(e,t){return e.prepare("SELECT doc_count FROM dedup_meta WHERE project = ?").get(t)?.doc_count??0}function mo(e,t,r){let n=po(e,t),s=r===void 0?e.prepare("SELECT token, df FROM token_df WHERE project = ?").all(t):e.prepare("SELECT token, df FROM token_df WHERE project = ? AND token IN (SELECT value FROM json_each(?))").all(t,JSON.stringify([...new Set(r)])),o=new Map(s.map((i)=>[i.token,i.df]));return{idfFn:co((i)=>o.get(i)??0,n),docCount:n}}function fo(e){return e.prepare("INSERT OR IGNORE INTO observation_dedup_candidates (observation_id, duplicate_of_id, project, method, score, status, created_at, created_at_epoch) VALUES (?, ?, ?, ?, ?, ?, ?, ?)")}function ho(e,t,r){return po(e,t)>=r}function el(e,t,r=Number.POSITIVE_INFINITY){return e.transaction(()=>{let n=e.prepare("SELECT COUNT(*) c FROM observations WHERE project = ?").get(t).c;if(n>r)return m.warn("DEDUP",`Skipping dedup backfill for project ${t}: ${n} rows exceeds cap ${r} (CLAUDE_MEM_DEDUP_MAX_BACKFILL_ROWS)`),0;let s=e.prepare("SELECT o.id, o.title, o.agent_id, o.agent_type, s.platform_source FROM observations o LEFT JOIN sdk_sessions s ON s.memory_session_id = o.memory_session_id WHERE o.project = ?").all(t),o=e.prepare("UPDATE observations SET title_norm_key = ? WHERE id = ?"),i=e.prepare("INSERT INTO token_df (project, token, df) VALUES (?, ?, ?)"),c=new Map;for(let a of s){o.run(Et(t,a.platform_source,a.title,ke(a.agent_id,a.agent_type)),a.id);for(let d of new Set(xe(a.title)))c.set(d,(c.get(d)??0)+1)}e.prepare("DELETE FROM token_df WHERE project = ?").run(t);for(let[a,d]of c)i.run(t,a,d);return e.prepare("INSERT INTO dedup_meta (project, doc_count, last_rebuild_doc_count, deleted_since_rebuild) VALUES (?, ?, ?, 0) ON CONFLICT(project) DO UPDATE SET doc_count = excluded.doc_count, last_rebuild_doc_count = excluded.last_rebuild_doc_count, deleted_since_rebuild = 0").run(t,s.length,s.length),s.length}).immediate()}function tl(e,t,r){let n=Math.trunc(r.maxBackfillRows),s=Number.isSafeInteger(n)&&n<Number.MAX_SAFE_INTEGER?Math.max(0,n)+1:-1,o=e.prepare("SELECT id, title FROM observations WHERE project = ? AND title IS NOT NULL ORDER BY id ASC LIMIT ?").all(t,s);if(o.length<2)return 0;if(o.length>r.maxBackfillRows)return m.warn("DEDUP",`Skipping dedup sweep for project ${t}: more than ${r.maxBackfillRows} rows`),0;let{idfFn:i,docCount:c}=mo(e,t),a={cosineThreshold:r.cosineThreshold,vetoThetaIdf:_o(r.idfVetoDf,c),minSharedTokens:r.minSharedTokens},d=o.map((L)=>new Set(xe(L.title))),u=new Map;for(let L of d)for(let D of L)u.set(D,(u.get(D)??0)+1);let l=Math.max(2,Math.ceil(Math.sqrt(o.length))*4),E=new Map;d.forEach((L,D)=>{for(let b of L){let _=u.get(b);if(_<2||_>l)continue;let O=E.get(b);if(!O)O={ids:[],cursor:0},E.set(b,O);O.ids.push(D)}});let p=fo(e),h=new Date().toISOString(),T=Date.now(),S=0,g=new Uint32Array(o.length),C=[],k=Array(o.length);for(let L=0;L<o.length;L++){for(let b of d[L]){let _=E.get(b);if(!_)continue;let{ids:O}=_;while(_.cursor<O.length&&O[_.cursor]<=L)_.cursor++;for(let f=_.cursor;f<O.length;f++){let A=O[f],v=g[A];if(v===0)C.push(A);g[A]=v+1}}if(C.length===0)continue;let D;for(let b=0;b<C.length;b++){let _=C[b],O=g[_];if(g[_]=0,O<r.minSharedTokens)continue;D??=k[L]??=$t(o[L].title,i,a.vetoThetaIdf,d[L]);let f=k[_]??=$t(o[_].title,i,a.vetoThetaIdf,d[_]),A=Eo(D,f,a);if(A.tier==="candidate")S+=p.run(o[_].id,o[L].id,t,A.method,A.score,"pending",h,T).changes}C.length=0}return S}function To(e,t){return e.prepare("SELECT DISTINCT project FROM observations").all().map((n)=>n.project).map((n)=>{let s=el(e,n,t.maxBackfillRows),o=tl(e,n,t);return{project:n,docs:s,candidates:o}})}function go(e,t,r,n,s){if(!n)return 0;let o=(L)=>e.prepare(`SELECT id, title, created_at_epoch FROM observations WHERE project = ? AND id != ? AND title IS NOT NULL AND created_at_epoch ${L} ${Qe} ORDER BY created_at_epoch DESC, id DESC LIMIT ?`).all(t,r,s.maxScan),i=o(">="),c=o("<"),a=[...i,...c].sort((L,D)=>he(D.created_at_epoch)-he(L.created_at_epoch)||D.id-L.id).slice(0,s.maxScan);if(a.length===0)return 0;let d=xe(n),u=new Set(d),l=a.map((L)=>{let D=xe(L.title);for(let b of D)u.add(b);return D}),{idfFn:E,docCount:p}=mo(e,t,u),h={cosineThreshold:s.cosineThreshold,vetoThetaIdf:_o(s.idfVetoDf,p),minSharedTokens:s.minSharedTokens};if(a.length===s.maxScan)m.debug("DEDUP",`Tier-1 scan hit MAX_SCAN=${s.maxScan} for project ${t}; older rows covered by dedup-scan`);let T=fo(e),S=new Date().toISOString(),g=Date.now(),C=$t(n,E,h.vetoThetaIdf,d),k=0;for(let L=0;L<a.length;L++){let D=a[L],b=$t(D.title,E,h.vetoThetaIdf,l[L]),_=Eo(C,b,h);if(_.tier==="candidate")k+=T.run(r,D.id,t,_.method,_.score,"pending",S,g).changes}return k}var Ft=["private","claude-mem-context","system_instruction","system-instruction","persisted-output","system-reminder"],rl=new Set(Ft),So=/<([A-Za-z_][A-Za-z0-9_-]*)/y,Ao=/<\/([A-Za-z_][A-Za-z0-9_-]*)\s*>/y;function nl(e){let t=Object.fromEntries(Ft.map((u)=>[u,0]));if(!e.includes("<"))return{text:e,counts:t,total:0};let r=e.length,n=-1,s=new Map,o=[],i=0,c=0;while(c<r){if(e.charCodeAt(c)!==60){c+=1;continue}Ao.lastIndex=c;let u=Ao.exec(e);if(u){let E=u[1],p=s.get(E),h=p&&p.head<p.items.length?p.items[p.head]:void 0;if(h&&c>=h.attrEnd)p.head+=1,o.push([h.start,c+u[0].length]),t[E]+=1,i+=1;c+=u[0].length;continue}So.lastIndex=c;let l=So.exec(e);if(l&&rl.has(l[1])){let E=l[1],p=c+l[0].length;if(p>n){let S=e.indexOf(">",p);n=S===-1?r:S}let h={start:c,attrEnd:n},T=s.get(E);if(T)T.items.push(h);else s.set(E,{items:[h],head:0});c=p;continue}c+=1}o.sort((u,l)=>u[0]-l[0]);let a="",d=0;for(let[u,l]of o){if(u>d)a+=e.slice(d,u);if(l>d)d=l}return a+=e.slice(d),{text:a,counts:t,total:i}}var Ro=100;function sl(e){return ol(e,nl(e))}function ol(e,{text:t,counts:r,total:n}){if(n>Ro)m.warn("SYSTEM","tag count exceeds limit",void 0,{tagCount:n,maxAllowed:Ro,contentLength:e.length});return{stripped:me(t.trim(),ut()).redacted,counts:r}}function Pe(e){return sl(e).stripped}var il=["task-notification"],bf=new RegExp(`^\\s*<(${il.join("|")})\\b[^>]*>(?:(?!<\\1\\b|</\\1\\b)[\\s\\S])*</\\1>\\s*$`);function No(e,t,r){let n=Math.min(e.length,Math.max(0,Math.floor(t))),s=Math.max(n,e.length-Math.max(0,Math.floor(r))),o=(i)=>{let c=e.charCodeAt(i-1),a=e.charCodeAt(i);return c>=55296&&c<=56319&&a>=56320&&a<=57343};if(o(n))n--;if(o(s))s++;return{head:e.slice(0,n),tail:e.slice(s)}}var Oe=4000,pt="[media prompt]",Oo="";function be(e){let t=Pe(e).trim();if(t.length<=Oe)return t;return m.debug("DB","Truncated stored prompt text to the configured cap",{originalLength:t.length,storedLength:Oe}),`${No(t,Oe-1,0).head}…`}function bo(e){return e.length>=Oe-1&&e.endsWith("…")}function Io(e,t,r,n,s){let o=Date.now()-n,i=s!==void 0?"up.session_db_id = ?":"up.content_session_id = ?",c=s??t;return e.prepare(`
    SELECT
      up.*,
      s.memory_session_id,
      s.project,
      COALESCE(s.platform_source, '${R}') as platform_source
    FROM user_prompts up
    JOIN sdk_sessions s ON up.session_db_id = s.id
    WHERE ${i}
      AND up.prompt_text = ?
      AND up.created_at_epoch >= ?
    ORDER BY up.created_at_epoch DESC
    LIMIT 1
  `).get(c,r,o)??void 0}function Lo(e,t){let r=e.prepare(`
    SELECT up.prompt_number AS promptNumber, up.prompt_text AS text, up.submitted_by_agent_id AS agentId
    FROM user_prompts up
    WHERE up.session_db_id = ?
      AND (up.submitted_by_agent_id IS NULL OR up.submitted_by_agent_id = '${Oo}')
      AND ${et}
    ORDER BY up.prompt_number ASC, up.created_at_epoch ASC, up.id ASC
  `).all(t),n=r.flatMap((s,o)=>s.agentId===null?[]:[{promptNumber:s.promptNumber,text:s.text,isFirstOfSession:o===0,isStoredCopyCut:bo(s.text)}]);return{prompts:n,unattributedPromptCount:r.length-n.length}}var Co=120,al=new RegExp(`<(?:${Ft.join("|")})(?=[\\s>/])`,"i");function cl(e){let t=Pe(e.length>Oe?e.slice(0,Oe):e),r=t.search(al);return r<0?t:t.slice(0,r)}function yo(e){if(!e)return null;let t=cl(e).trim();if(!t||t===pt)return null;let r=Array.from(t);if(r.length<=Co)return t;return`${r.slice(0,Co-1).join("").trimEnd()}…`}var Do=5000,ul=4194304,Fe=81;function vo(e){let t=e.prepare("PRAGMA user_version");try{return t.get().user_version}finally{t.finalize()}}class zr extends Error{reason="schema_newer_than_binary";constructor(e){super(e);this.name="SchemaNewerThanBinaryError"}}function Bt(e,t){e.run(`PRAGMA busy_timeout = ${Do}`);let r=vo(e);if(r<=t)return;throw new zr(`SQLite database has schema v${r}; this claude-mem knows up to schema v${t}. Upgrade claude-mem before opening this database.`)}function Ht(e,t){if(Bt(e,t),vo(e)<t)e.run(`PRAGMA user_version = ${t}`)}function Mo(e,t){e.transaction(()=>Ht(e,t)).immediate()}function dl(e){let t=e.prepare(`
    SELECT name
    FROM sqlite_master
    WHERE type = 'table'
      AND name NOT LIKE 'sqlite_%'
    LIMIT 1
  `);try{return t.get()!=null}finally{t.finalize()}}function $e(e,t,r){try{e.run(t)}catch(n){let s=n instanceof Error?n:Error(String(n));throw m.warn("DB",`Failed to apply SQLite pragma ${r}`,{sql:t},s),n}}function Xr(e,t={}){let{enableWal:r=!0,enableIncrementalAutoVacuum:n=!0}=t;if($e(e,`PRAGMA busy_timeout = ${Do}`,"busy_timeout"),$e(e,"PRAGMA foreign_keys = ON","foreign_keys"),$e(e,"PRAGMA synchronous = NORMAL","synchronous"),$e(e,`PRAGMA journal_size_limit = ${ul}`,"journal_size_limit"),n&&!dl(e))$e(e,"PRAGMA auto_vacuum = INCREMENTAL","auto_vacuum");if(r)$e(e,"PRAGMA journal_mode = WAL","journal_mode")}var Wf=Date.UTC(2027,0,1);var ll=80;function Uo(e,t){return e.query("SELECT 1 FROM sqlite_master WHERE type = ? AND name = ?").get("table",t)!==null}function xo(e,t){e.transaction(()=>{if(!Uo(e,"observer_usage_tracking")){if(e.run(`CREATE TABLE IF NOT EXISTS observer_model_calls (
        call_id TEXT PRIMARY KEY,
        session_db_id INTEGER NOT NULL,
        ended_at_epoch INTEGER NOT NULL,
        provider TEXT NOT NULL,
        model TEXT,
        billing TEXT NOT NULL,
        input_tokens INTEGER NOT NULL,
        cache_creation_tokens INTEGER NOT NULL,
        cache_read_tokens INTEGER NOT NULL,
        output_tokens INTEGER NOT NULL,
        has_reported_usage INTEGER NOT NULL,
        call_count INTEGER NOT NULL DEFAULT 1,
        cache_creation_1h_tokens INTEGER
      )`),e.run("CREATE INDEX IF NOT EXISTS idx_observer_model_calls_ended_at ON observer_model_calls(ended_at_epoch)"),!Uo(e,"observer_usage_legacy_daily"))pl(e,t);e.run(`CREATE TABLE observer_usage_tracking (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        tracked_since_epoch INTEGER NOT NULL
      )`),e.query("INSERT INTO observer_usage_tracking (id, tracked_since_epoch) VALUES (1, ?)").run(t)}e.query("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(ll,new Date(t).toISOString())}).immediate()}var wo=86400000,_l=1000000000000;function El(e,t){return(Math.floor(e/wo)-(t-1))*wo}function pl(e,t){e.run(`CREATE TABLE observer_usage_legacy_daily (
    day_utc TEXT NOT NULL,
    model TEXT NOT NULL,
    discovery_tokens INTEGER NOT NULL,
    PRIMARY KEY (day_utc, model)
  ) WITHOUT ROWID`);let r=El(t,30);e.query(`
    WITH old_observations AS (
      SELECT memory_session_id, prompt_number, generated_by_model AS model, discovery_tokens,
        CASE WHEN created_at_epoch < $millis THEN created_at_epoch * 1000 ELSE created_at_epoch END AS stamp
      FROM observations
      WHERE origin_device_id IS NULL AND (
        (created_at_epoch >= $start AND created_at_epoch < $cutover AND created_at_epoch >= $millis)
        OR (created_at_epoch >= $start / 1000.0 AND created_at_epoch < $cutover / 1000.0 AND created_at_epoch < $millis)
      )
    ),
    old_summaries AS (
      SELECT memory_session_id, prompt_number, discovery_tokens,
        CASE WHEN created_at_epoch < $millis THEN created_at_epoch * 1000 ELSE created_at_epoch END AS stamp
      FROM session_summaries
      WHERE origin_device_id IS NULL AND discovery_tokens > 0 AND (
        (created_at_epoch >= $start AND created_at_epoch < $cutover AND created_at_epoch >= $millis)
        OR (created_at_epoch >= $start / 1000.0 AND created_at_epoch < $cutover / 1000.0 AND created_at_epoch < $millis)
      )
    ),
    observation_turns AS (
      SELECT memory_session_id, stamp,
        CASE WHEN MIN(prompt_number) = MAX(prompt_number) THEN MIN(prompt_number) END AS prompt_number,
        SUM(DISTINCT CASE WHEN discovery_tokens > 0 THEN discovery_tokens END) AS tokens,
        CASE WHEN COUNT(DISTINCT COALESCE(model, '')) = 1 THEN COALESCE(MIN(model), '') ELSE '' END AS model
      FROM old_observations
      GROUP BY memory_session_id, stamp
    ),
    evidence AS (
      SELECT memory_session_id, stamp, tokens, model FROM observation_turns
      UNION ALL
      SELECT summary.memory_session_id, summary.stamp, MAX(summary.discovery_tokens), NULL
      FROM old_summaries summary
      -- Updating a summary can move its timestamp while keeping the original token count.
      -- Only an equal count for the same prompt suggests a shared legacy call.
      WHERE NOT EXISTS (
        SELECT 1 FROM observation_turns turn
        WHERE turn.memory_session_id = summary.memory_session_id
          AND turn.prompt_number = summary.prompt_number AND summary.prompt_number <> 0
          AND turn.stamp < summary.stamp AND turn.tokens = summary.discovery_tokens
      )
      GROUP BY memory_session_id, stamp
    ),
    turns AS (
      SELECT stamp, MAX(tokens) AS tokens, COALESCE(MAX(model), '') AS model
      FROM evidence
      GROUP BY memory_session_id, stamp
    )
    INSERT INTO observer_usage_legacy_daily (day_utc, model, discovery_tokens)
    SELECT strftime('%Y-%m-%d', stamp / 1000.0, 'unixepoch'), model, SUM(tokens)
    FROM turns
    WHERE tokens > 0
    GROUP BY 1, 2
  `).run({$start:r,$cutover:t,$millis:_l})}function Kr(e){let t=`a.id IN (${e.candidateAttachmentIdsSql})
      AND a.state!='deleted'
      AND NOT EXISTS (SELECT 1 FROM media_event_refs r
        WHERE r.attachment_id=a.id AND NOT (${e.eventRefsBeingRemovedSql}))
      AND NOT EXISTS (SELECT 1 FROM observation_media_links l
        WHERE l.attachment_id=a.id AND NOT (${e.observationLinksBeingRemovedSql}))`;return[`INSERT OR IGNORE INTO media_cleanup_jobs (attachment_id, directory, queued_at)
      SELECT a.id, a.id, CAST(strftime('%s','now') AS INTEGER)*1000 FROM media_attachments a
      WHERE ${t}`,`INSERT OR IGNORE INTO media_cloud_deletions (attachment_id, queued_at)
      SELECT a.id, CAST(strftime('%s','now') AS INTEGER)*1000 FROM media_attachments a
      WHERE ${t}
        AND a.origin='native' AND (a.upload_state='uploaded' OR a.upload_attempts>0)`,`UPDATE media_attachments SET state='deleted', upload_state='cancelled'
      WHERE id IN (SELECT a.id FROM media_attachments a WHERE ${t})`]}var jt="SELECT event_key FROM media_events WHERE session_db_id=OLD.id",ml=Kr({candidateAttachmentIdsSql:"SELECT attachment_id FROM observation_media_links WHERE observation_id=OLD.id",eventRefsBeingRemovedSql:"0",observationLinksBeingRemovedSql:"l.observation_id=OLD.id"}),fl=Kr({candidateAttachmentIdsSql:`SELECT attachment_id FROM media_event_refs WHERE event_key IN (${jt})`,eventRefsBeingRemovedSql:`r.event_key IN (${jt})`,observationLinksBeingRemovedSql:"0"}),Jf=Kr({candidateAttachmentIdsSql:"SELECT attachment_id FROM media_event_refs WHERE event_key=$eventKey",eventRefsBeingRemovedSql:"r.event_key=$eventKey",observationLinksBeingRemovedSql:"0"});function ko(e){e.transaction(()=>{e.exec(`
      CREATE TABLE IF NOT EXISTS media_events (
        event_key TEXT PRIMARY KEY, session_db_id INTEGER NOT NULL,
        platform TEXT NOT NULL, event_identity TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'retained' CHECK(state IN ('retained','deleted')),
        result_state TEXT NOT NULL DEFAULT 'unprocessed' CHECK(result_state IN ('unprocessed','stored','skipped')),
        created_at INTEGER NOT NULL
      );
      CREATE INDEX IF NOT EXISTS idx_media_events_session ON media_events(session_db_id);
      CREATE TABLE IF NOT EXISTS media_attachments (
        id TEXT PRIMARY KEY, replay_key TEXT NOT NULL UNIQUE, provenance TEXT NOT NULL,
        recipe TEXT NOT NULL CHECK(recipe IN ('screenshot-v1','photo-v1')),
        state TEXT NOT NULL CHECK(state IN ('converting','ready','failed','deleted')),
        failure_code TEXT, encoder_version TEXT, variants TEXT,
        lease_until INTEGER NOT NULL DEFAULT 0,
        upload_state TEXT NOT NULL DEFAULT 'pending' CHECK(upload_state IN ('pending','uploaded','failed','cancelled')),
        created_at INTEGER NOT NULL
      );
      CREATE TABLE IF NOT EXISTS media_event_refs (
        event_key TEXT NOT NULL, attachment_id TEXT NOT NULL, label TEXT NOT NULL,
        PRIMARY KEY(event_key,attachment_id), UNIQUE(event_key,label),
        FOREIGN KEY(event_key) REFERENCES media_events(event_key),
        FOREIGN KEY(attachment_id) REFERENCES media_attachments(id)
      );
      CREATE TABLE IF NOT EXISTS observation_media_links (
        observation_id INTEGER NOT NULL, attachment_id TEXT NOT NULL, event_key TEXT NOT NULL,
        label TEXT NOT NULL, inspection TEXT NOT NULL DEFAULT 'uninspected'
          CHECK(inspection IN ('inspected','uninspected')),
        PRIMARY KEY(observation_id,attachment_id),
        FOREIGN KEY(attachment_id) REFERENCES media_attachments(id)
      );
      CREATE INDEX IF NOT EXISTS idx_media_links_attachment ON observation_media_links(attachment_id);
      CREATE TABLE IF NOT EXISTS media_cleanup_jobs (
        attachment_id TEXT PRIMARY KEY, directory TEXT NOT NULL,
        queued_at INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
        retry_at INTEGER NOT NULL DEFAULT 0, last_error TEXT
      );
      CREATE INDEX IF NOT EXISTS idx_media_event_refs_attachment ON media_event_refs(attachment_id);
      -- v70: durable source-event -> observation result mapping, written in the
      -- storeObservations transaction so a replayed event recovers its committed
      -- result without another model call.
      CREATE TABLE IF NOT EXISTS media_event_results (
        event_key TEXT NOT NULL, observation_id INTEGER NOT NULL,
        PRIMARY KEY(event_key, observation_id)
      );
      CREATE INDEX IF NOT EXISTS idx_media_event_results_observation ON media_event_results(observation_id);
      -- v71: durable cloud media deletions (offline-safe). Drained by
      -- MediaCloudSync; a row survives restarts and reconnects.
      CREATE TABLE IF NOT EXISTS media_cloud_deletions (
        attachment_id TEXT PRIMARY KEY, queued_at INTEGER NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0, retry_at INTEGER NOT NULL DEFAULT 0, last_error TEXT
      );
    `),mt(e,"media_attachments","origin","TEXT NOT NULL DEFAULT 'native'"),mt(e,"media_attachments","upload_attempts","INTEGER NOT NULL DEFAULT 0"),mt(e,"media_attachments","upload_retry_at","INTEGER NOT NULL DEFAULT 0"),mt(e,"media_attachments","upload_error","TEXT"),e.exec("CREATE INDEX IF NOT EXISTS idx_media_attachments_upload ON media_attachments(upload_state, upload_retry_at)"),mt(e,"media_events","carry_prompt_number","INTEGER"),e.exec(`CREATE INDEX IF NOT EXISTS idx_media_events_carry ON media_events(session_db_id, carry_prompt_number)
      WHERE carry_prompt_number IS NOT NULL`),e.exec(`
      -- Recreated every startup so an older trigger definition never lingers.
      DROP TRIGGER IF EXISTS media_observation_delete;
      CREATE TRIGGER media_observation_delete AFTER DELETE ON observations BEGIN
        ${ml.join(`;
        `)};
        DELETE FROM observation_media_links WHERE observation_id=OLD.id;
        DELETE FROM media_event_results WHERE observation_id=OLD.id;
      END;
      DROP TRIGGER IF EXISTS media_session_delete;
      CREATE TRIGGER media_session_delete BEFORE DELETE ON sdk_sessions BEGIN
        ${fl.join(`;
        `)};
        DELETE FROM media_event_refs WHERE event_key IN (${jt});
        DELETE FROM media_event_results WHERE event_key IN (${jt});
        UPDATE media_events SET state='deleted' WHERE session_db_id=OLD.id;
      END;
    `);let t=new Date().toISOString();e.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(69,t),e.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(70,t),e.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(71,t),e.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(72,t)})()}function mt(e,t,r,n){if(e.prepare(`PRAGMA table_info(${t})`).all().some((o)=>o.name===r))return;e.exec(`ALTER TABLE ${t} ADD COLUMN ${r} ${n}`)}var Vr=new RegExp("[\\p{Script=Han}\\p{Script=Hiragana}\\p{Script=Katakana}\\p{Script=Hangul}\\p{Script=Myanmar}\\p{Script=Bopomofo}\\u31F0-\\u31FF\\uFF66-\\uFF9F\\u0E00-\\u0EFF\\u1000-\\u109F\\u1780-\\u17FF\\u3040-\\u30FF\\u3100-\\u318F\\u3400-\\u4DBF\\u4E00-\\u9FFF\\uAC00-\\uD7AF\\uF900-\\uFAFF]","u"),eh=new RegExp("[\\p{Script=Han}\\p{Script=Hiragana}\\p{Script=Katakana}\\p{Script=Hangul}\\p{Script=Myanmar}\\p{Script=Bopomofo}\\u31F0-\\u31FF\\uFF66-\\uFF9F\\u0E00-\\u0EFF\\u1000-\\u109F\\u1780-\\u17FF\\u3040-\\u30FF\\u3100-\\u318F\\u3400-\\u4DBF\\u4E00-\\u9FFF\\uAC00-\\uD7AF\\uF900-\\uFAFF]+|[^\\s\\p{Script=Han}\\p{Script=Hiragana}\\p{Script=Katakana}\\p{Script=Hangul}\\p{Script=Myanmar}\\p{Script=Bopomofo}\\u31F0-\\u31FF\\uFF66-\\uFF9F\\u0E00-\\u0EFF\\u1000-\\u109F\\u1780-\\u17FF\\u3040-\\u30FF\\u3100-\\u318F\\u3400-\\u4DBF\\u4E00-\\u9FFF\\uAC00-\\uD7AF\\uF900-\\uFAFF]+","gu");var th=new RegExp("(?<=[\\p{Script=Han}\\p{Script=Hiragana}\\p{Script=Katakana}\\p{Script=Hangul}\\p{Script=Myanmar}\\p{Script=Bopomofo}\\u31F0-\\u31FF\\uFF66-\\uFF9F\\u0E00-\\u0EFF\\u1000-\\u109F\\u1780-\\u17FF\\u3040-\\u30FF\\u3100-\\u318F\\u3400-\\u4DBF\\u4E00-\\u9FFF\\uAC00-\\uD7AF\\uF900-\\uFAFF])\\+(?=[\\p{Script=Han}\\p{Script=Hiragana}\\p{Script=Katakana}\\p{Script=Hangul}\\p{Script=Myanmar}\\p{Script=Bopomofo}\\u31F0-\\u31FF\\uFF66-\\uFF9F\\u0E00-\\u0EFF\\u1000-\\u109F\\u1780-\\u17FF\\u3040-\\u30FF\\u3100-\\u318F\\u3400-\\u4DBF\\u4E00-\\u9FFF\\uAC00-\\uD7AF\\uF900-\\uFAFF])","gu");var Gt=(e)=>`(SELECT state = 'ready' OR ${e}.id <= cursor FROM tool_uses_search_schema WHERE id = 1)`,fh=`
CREATE TRIGGER tool_uses_fts_ai AFTER INSERT ON tool_uses WHEN ${Gt("new")} BEGIN
  INSERT INTO tool_uses_fts(rowid, tool_input, tool_response) VALUES(new.id, new.tool_input, new.tool_response);
END;
CREATE TRIGGER tool_uses_fts_ad AFTER DELETE ON tool_uses WHEN ${Gt("old")} BEGIN
  INSERT INTO tool_uses_fts(tool_uses_fts, rowid, tool_input, tool_response)
    VALUES('delete', old.id, old.tool_input, old.tool_response);
END;
CREATE TRIGGER tool_uses_fts_au AFTER UPDATE OF id, tool_input, tool_response ON tool_uses
WHEN old.id IS NOT new.id OR old.tool_input IS NOT new.tool_input OR old.tool_response IS NOT new.tool_response BEGIN
  INSERT INTO tool_uses_fts(tool_uses_fts, rowid, tool_input, tool_response)
    SELECT 'delete', old.id, old.tool_input, old.tool_response WHERE ${Gt("old")};
  INSERT INTO tool_uses_fts(rowid, tool_input, tool_response)
    SELECT new.id, new.tool_input, new.tool_response WHERE ${Gt("new")};
END;`;import{createHash as Al}from"node:crypto";var Ho=["title","subtitle","narrative","text"],jo=["facts","concepts"],Wo=["files_read","files_modified"],Go=["project","type"],zo=["request","investigated","learned","completed","next_steps","notes"];var Oh=1024n*1024n;function Fo(e){return`CASE WHEN json_valid(${e}) AND instr(${e}, char(0)) = 0 THEN
    CASE WHEN json_type(${e}) IN ('array', 'text') THEN coalesce((
      SELECT group_concat(value, ' ') FROM json_each(${e}) WHERE type = 'text'
    ), '') ELSE '' END
    ELSE ${e} END`}function Rl(e,t){let r=Ho.map((s)=>`${e}.${s}`),n=jo.map((s)=>`${e}.${s}`);if(!t)return[...r,...n];return[...r,...n.map(Fo),...Go.map((s)=>`${e}.${s}`),...Wo.map((s)=>Fo(`${e}.${s}`))]}function Nl(e,t){let r=zo.map((n)=>`${e}.${n}`);return t?[...r,`${e}.project`]:r}function Bo(e,t,r){return{index:`${e}_substring_fts`,cursor:`${e}_substring_cursor`,bodyVersion:Al("sha256").update(JSON.stringify([Ol(r,"row"),t])).digest("hex"),triggers:[`${e}_substring_ai`,`${e}_substring_ad`,`${e}_substring_au`],indexedColumns:["id",...t],columns:r}}var bh={observations:Bo("observation",[...Ho,...jo,...Go,...Wo],Rl),session_summaries:Bo("summary",[...zo,"project"],Nl)};function Ol(e,t){return e(t,!0).map((r)=>`coalesce(${r}, '')`).join(" || ' ' || ")}var bl=new Set(["HTTP_PROXY","HTTPS_PROXY","ALL_PROXY","NO_PROXY","http_proxy","https_proxy","all_proxy","no_proxy","npm_config_proxy","npm_config_https_proxy","npm_config_noproxy","NODE_USE_ENV_PROXY","node_use_env_proxy","NODE_EXTRA_CA_CERTS"]),Dh=new Set(["CLAUDE_CODE_OAUTH_TOKEN","CLAUDE_CODE_GIT_BASH_PATH","CLAUDE_CODE_TMPDIR","CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS","CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC","CLAUDE_CODE_PATH","CLAUDE_CODE_USE_BEDROCK","CLAUDE_CODE_USE_VERTEX","CLAUDE_CODE_USE_FOUNDRY","CLAUDE_CODE_SKIP_BEDROCK_AUTH","CLAUDE_CODE_SKIP_VERTEX_AUTH","CLAUDE_CODE_SKIP_FOUNDRY_AUTH","ANTHROPIC_BEDROCK_BASE_URL","AWS_REGION","AWS_PROFILE","AWS_ACCESS_KEY_ID","AWS_SECRET_ACCESS_KEY","AWS_SESSION_TOKEN","ANTHROPIC_VERTEX_PROJECT_ID","CLOUD_ML_REGION","GOOGLE_APPLICATION_CREDENTIALS",...bl]);var Il=16,Ll=20000,Ph=(Ll+2)*65*3+65536;var Cl=32;var $h=Cl*Il;function Zr(e,t){if(!t||t.hiddenCommitShas.length===0)return null;return{sql:`(${e} IS NULL OR ${e} NOT IN (SELECT value FROM json_each(?)))`,params:[JSON.stringify(t.hiddenCommitShas)]}}var qr=`
  CREATE TRIGGER IF NOT EXISTS observations_ai AFTER INSERT ON observations BEGIN
    INSERT INTO observations_fts(rowid, title, subtitle, narrative, text, facts, concepts)
    VALUES (new.id, new.title, new.subtitle, new.narrative, new.text, new.facts, new.concepts);
  END;

  CREATE TRIGGER IF NOT EXISTS observations_ad AFTER DELETE ON observations BEGIN
    INSERT INTO observations_fts(observations_fts, rowid, title, subtitle, narrative, text, facts, concepts)
    VALUES('delete', old.id, old.title, old.subtitle, old.narrative, old.text, old.facts, old.concepts);
  END;

  CREATE TRIGGER IF NOT EXISTS observations_au
  AFTER UPDATE OF title, subtitle, narrative, text, facts, concepts ON observations BEGIN
    INSERT INTO observations_fts(observations_fts, rowid, title, subtitle, narrative, text, facts, concepts)
    VALUES('delete', old.id, old.title, old.subtitle, old.narrative, old.text, old.facts, old.concepts);
    INSERT INTO observations_fts(rowid, title, subtitle, narrative, text, facts, concepts)
    VALUES (new.id, new.title, new.subtitle, new.narrative, new.text, new.facts, new.concepts);
  END;
`,Yr=`
  CREATE TRIGGER IF NOT EXISTS session_summaries_ai AFTER INSERT ON session_summaries BEGIN
    INSERT INTO session_summaries_fts(rowid, request, investigated, learned, completed, next_steps, notes)
    VALUES (new.id, new.request, new.investigated, new.learned, new.completed, new.next_steps, new.notes);
  END;

  CREATE TRIGGER IF NOT EXISTS session_summaries_ad AFTER DELETE ON session_summaries BEGIN
    INSERT INTO session_summaries_fts(session_summaries_fts, rowid, request, investigated, learned, completed, next_steps, notes)
    VALUES('delete', old.id, old.request, old.investigated, old.learned, old.completed, old.next_steps, old.notes);
  END;

  CREATE TRIGGER IF NOT EXISTS session_summaries_au
  AFTER UPDATE OF request, investigated, learned, completed, next_steps, notes ON session_summaries BEGIN
    INSERT INTO session_summaries_fts(session_summaries_fts, rowid, request, investigated, learned, completed, next_steps, notes)
    VALUES('delete', old.id, old.request, old.investigated, old.learned, old.completed, old.next_steps, old.notes);
    INSERT INTO session_summaries_fts(rowid, request, investigated, learned, completed, next_steps, notes)
    VALUES (new.id, new.request, new.investigated, new.learned, new.completed, new.next_steps, new.notes);
  END;
`;var zt=(e)=>`CASE WHEN json_valid(o.body) THEN json_extract(o.body, '$.payload.${e}') END`,Dl={kind:"o.kind",localId:"o.origin_local_id",rev:"o.entity_rev",deleted:"o.deleted",project:zt("project"),memory:zt("memory_session_id"),content:zt("content_session_id"),merged:zt("merged_into_project")};var wT=jr("list_name");function Xo(e){if(e.run(`CREATE TABLE IF NOT EXISTS sync_recovery_jobs (
    id TEXT PRIMARY KEY, preview_token TEXT NOT NULL UNIQUE, device_id TEXT NOT NULL,
    scope_json TEXT NOT NULL, epoch TEXT, status TEXT NOT NULL, pause_reason TEXT,
    created_at_epoch INTEGER NOT NULL, updated_at_epoch INTEGER NOT NULL)`),e.run(`CREATE TABLE IF NOT EXISTS sync_recovery_items (
    job_id TEXT NOT NULL, kind TEXT NOT NULL, origin_local_id TEXT NOT NULL, entity_id TEXT NOT NULL,
    selected_rev TEXT NOT NULL, selected_sha256 TEXT NOT NULL, estimated_bytes INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'selected', queued_rev TEXT, queued_sha256 TEXT, queued_epoch TEXT,
    acknowledged_epoch TEXT, detail TEXT, updated_at_epoch INTEGER NOT NULL,
    PRIMARY KEY(job_id, kind, origin_local_id))`),!e.query("PRAGMA table_info(sync_recovery_items)").all().some((r)=>r.name==="queued_epoch"))e.run("ALTER TABLE sync_recovery_items ADD COLUMN queued_epoch TEXT");e.run("CREATE INDEX IF NOT EXISTS idx_sync_recovery_selection ON sync_recovery_items(job_id, status, kind, origin_local_id)"),e.run("CREATE INDEX IF NOT EXISTS idx_sync_recovery_entity_revision ON sync_recovery_items(entity_id, queued_rev, queued_sha256)"),e.run("CREATE INDEX IF NOT EXISTS idx_sync_recovery_jobs_active ON sync_recovery_jobs(device_id, status, created_at_epoch)"),e.run(`CREATE TABLE IF NOT EXISTS sync_recovery_receipts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL, entity_id TEXT NOT NULL,
    entity_rev TEXT NOT NULL, operation_sha256 TEXT NOT NULL, epoch TEXT, event TEXT NOT NULL,
    created_at_epoch INTEGER NOT NULL)`)}var Ko=`CASE WHEN json_valid(o.concepts) THEN CASE
    WHEN json_type(o.concepts) = 'array' THEN o.concepts
    WHEN json_type(o.concepts) = 'text' THEN json_array(json_extract(o.concepts, '$'))
    ELSE json_array(o.concepts) END ELSE json_array(o.concepts) END`;var Be=["observation","summary","prompt"];var ft={observation:["title","subtitle","narrative","text","facts"],summary:["request","investigated","learned","completed","next_steps","notes"],prompt:["prompt_text"]};function Vo(e){return e.map((t)=>t?.trim()).filter(Boolean).join(`
`)}function Ul(e){if(!e)return[];try{let t=JSON.parse(e);if(Array.isArray(t))return t.filter((r)=>typeof r==="string");return[typeof t==="string"?t:e]}catch{return[e]}}function Zo(e){return Vo(ft.observation.flatMap((t)=>t==="facts"?Ul(e.facts):[e[t]]))}function qo(e){return Vo(ft.summary.map((t)=>e[t]))}function Yo(e){return e.prompt_text?.trim()??""}var Jr={observation:{table:"observations",render:Zo},summary:{table:"session_summaries",render:qo},prompt:{table:"user_prompts",render:Yo}},He=8,eg=1<<He;function Jo(e){e.run(`
    CREATE TABLE IF NOT EXISTS search_vectors (
      doc_kind TEXT NOT NULL CHECK (doc_kind IN (${Be.map((t)=>`'${t}'`).join(", ")})),
      doc_id INTEGER NOT NULL,
      chunk INTEGER NOT NULL,
      model TEXT NOT NULL,
      dims INTEGER NOT NULL,
      scale REAL NOT NULL,
      vector BLOB NOT NULL,
      text_hash TEXT NOT NULL,
      created_at_epoch INTEGER NOT NULL,
      PRIMARY KEY (doc_kind, doc_id, chunk, model)
    ) WITHOUT ROWID
  `),e.run(`
    CREATE TABLE IF NOT EXISTS search_vector_failures (
      doc_kind TEXT NOT NULL CHECK (doc_kind IN (${Be.map((t)=>`'${t}'`).join(", ")})),
      doc_id INTEGER NOT NULL,
      model TEXT NOT NULL,
      text_hash TEXT NOT NULL,
      error TEXT NOT NULL,
      failed_at_epoch INTEGER NOT NULL,
      PRIMARY KEY (doc_kind, doc_id, model)
    ) WITHOUT ROWID
  `),e.run(`
    CREATE TABLE IF NOT EXISTS search_index_revisions (
      id INTEGER PRIMARY KEY CHECK (id = 1),
      documents INTEGER NOT NULL,
      vectors INTEGER NOT NULL
    );
    INSERT OR IGNORE INTO search_index_revisions VALUES (1, 0, 0);
  `);for(let t of["INSERT","UPDATE","DELETE"])e.run(`
      CREATE TRIGGER IF NOT EXISTS search_index_vectors_${t} AFTER ${t} ON search_vectors
      BEGIN UPDATE search_index_revisions SET vectors = vectors + 1 WHERE id = 1; END
    `),e.run(`
      CREATE TRIGGER IF NOT EXISTS search_index_failures_${t} AFTER ${t} ON search_vector_failures
      BEGIN UPDATE search_index_revisions SET vectors = vectors + 1 WHERE id = 1; END
    `);e.transaction(()=>{let t=e.query("SELECT 1 FROM sqlite_master WHERE name = 'search_index_pages'").get();if(e.run(`
      CREATE TABLE IF NOT EXISTS search_index_pages (
        kind TEXT NOT NULL, page INTEGER NOT NULL, documents INTEGER NOT NULL, vectors INTEGER NOT NULL,
        PRIMARY KEY (kind, page)
      ) WITHOUT ROWID
    `),!t){for(let n of Be)e.run(`INSERT INTO search_index_pages SELECT ?, id >> ${He}, 0, 0
          FROM ${Jr[n].table} GROUP BY id >> ${He}`,[n]);e.run(`INSERT OR IGNORE INTO search_index_pages SELECT doc_kind, doc_id >> ${He}, 0, 0
        FROM search_vectors GROUP BY doc_kind, doc_id >> ${He}`)}let r=(n,s,o)=>`
      INSERT INTO search_index_pages (kind, page, documents, vectors)
        VALUES (${n}, ${s} >> ${He}, ${o==="documents"?1:0}, ${o==="vectors"?1:0})
      ON CONFLICT (kind, page) DO UPDATE SET ${o} = ${o} + 1;
    `;for(let n of["INSERT","UPDATE","DELETE"]){let s=n==="UPDATE"?["OLD","NEW"]:[n==="INSERT"?"NEW":"OLD"];e.run(`CREATE TRIGGER IF NOT EXISTS search_index_page_vectors_${n} AFTER ${n} ON search_vectors
        BEGIN ${s.map((o)=>r(`${o}.doc_kind`,`${o}.doc_id`,"vectors")).join(" ")} END`),e.run(`CREATE TRIGGER IF NOT EXISTS search_index_page_failures_${n} AFTER ${n} ON search_vector_failures
        BEGIN ${s.map((o)=>r(`${o}.doc_kind`,`${o}.doc_id`,"vectors")).join(" ")} END`);for(let o of Be){let{table:i}=Jr[o],c=["id",...ft[o]],a=n==="UPDATE"?` OF ${c.join(", ")} ON ${i} WHEN ${c.map((d)=>`NEW.${d} IS NOT OLD.${d}`).join(" OR ")}`:` ON ${i}`;e.run(`CREATE TRIGGER IF NOT EXISTS search_index_page_${o}_${n} AFTER ${n}${a}
          BEGIN ${s.map((d)=>r(`'${o}'`,`${d}.id`,"documents")).join(" ")} END`)}}}).immediate();for(let t of Be){let{table:r}=Jr[t],n=["id",...ft[t]],s=`DELETE FROM search_vectors WHERE doc_kind = '${t}' AND doc_id = OLD.id; DELETE FROM search_vector_failures WHERE doc_kind = '${t}' AND doc_id = OLD.id;`,o="UPDATE search_index_revisions SET documents = documents + 1 WHERE id = 1;",i=n.map((c)=>`NEW.${c} IS NOT OLD.${c}`).join(" OR ");e.run(`
      CREATE TRIGGER IF NOT EXISTS search_vectors_${t}_delete AFTER DELETE ON ${r}
      BEGIN ${s} END;
      CREATE TRIGGER IF NOT EXISTS search_vectors_${t}_update
      AFTER UPDATE OF ${n.join(", ")} ON ${r}
      WHEN ${i}
      BEGIN ${s} END;
      CREATE TRIGGER IF NOT EXISTS search_vector_failures_${t}_delete AFTER DELETE ON ${r}
      BEGIN DELETE FROM search_vector_failures WHERE doc_kind = '${t}' AND doc_id = OLD.id; END;
      CREATE TRIGGER IF NOT EXISTS search_vector_failures_${t}_update
      AFTER UPDATE OF ${n.join(", ")} ON ${r}
      WHEN ${i}
      BEGIN DELETE FROM search_vector_failures WHERE doc_kind = '${t}' AND doc_id = OLD.id; END;
      CREATE TRIGGER IF NOT EXISTS search_index_${t}_insert AFTER INSERT ON ${r}
      BEGIN UPDATE search_index_revisions SET documents = documents + 1 WHERE id = 1; END;
      CREATE TRIGGER IF NOT EXISTS search_index_${t}_delete AFTER DELETE ON ${r}
      BEGIN UPDATE search_index_revisions SET documents = documents + 1 WHERE id = 1; END;
      CREATE TRIGGER IF NOT EXISTS search_index_${t}_update
      AFTER UPDATE OF ${n.join(", ")} ON ${r}
      WHEN ${i}
      BEGIN UPDATE search_index_revisions SET documents = documents + 1 WHERE id = 1; END;
    `)}}function Tt(e){let t=Object.values(e).filter((n)=>typeof n==="number");return Object.entries(e).filter(([n,s])=>t.indexOf(+n)===-1).map(([n,s])=>s)}function tn(e,t="|"){return e.map((r)=>cn(r)).join(t)}function gt(e,t){if(typeof t==="bigint")return t.toString();return t}function Qo(e){return e===null||e===void 0}function Xt(e){let t=e.startsWith("^")?1:0,r=e.endsWith("$")?e.length-1:e.length;return e.slice(t,r)}function je(e,t,r){Object.defineProperty(e,t,{value:r,writable:!0,enumerable:!0,configurable:!0})}function rn(e){let t=Object.getOwnPropertyDescriptor(e,"shape");return t?.get?t.get.raw:t?.value}function wl(...e){let t={};for(let r of e){let n=Object.getOwnPropertyDescriptors(r);Object.assign(t,n)}return Object.defineProperties({},t)}var nn="captureStackTrace"in Error?Error.captureStackTrace:(...e)=>{};function en(e){return typeof e==="object"&&e!==null&&!Array.isArray(e)}function Kt(e){if(en(e)===!1)return!1;let t=e.constructor;if(t===void 0)return!0;if(typeof t!=="function")return!0;let r=t.prototype;if(en(r)===!1)return!1;if(Object.prototype.hasOwnProperty.call(r,"isPrototypeOf")===!1)return!1;return!0}function sn(e){if(Kt(e))return{...e};if(Array.isArray(e))return[...e];if(e instanceof Map)return new Map(e);if(e instanceof Set)return new Set(e);return e}var ei=new Set(["string","number","symbol"]);function on(e){return e.replace(/[.*+?^${}()|[\]\\]/g,"\\$&")}function an(e,t,r){let n=new e._zod.constr(t??e._zod.def);if(!t||r?.parent)n._zod.parent=e;return n}function q(e){let t=e;if(!t)return{};if(typeof t==="string")return{error:()=>t};if(t?.message!==void 0){if(t?.error!==void 0)throw Error("Cannot specify both `message` and `error` params");t.error=t.message}if(delete t.message,typeof t.error==="string")return{...t,error:()=>t.error};return t}function cn(e){if(typeof e==="bigint")return e.toString()+"n";if(typeof e==="string")return`"${e}"`;return`${e}`}var un=(()=>({safeint:[Number.MIN_SAFE_INTEGER,Number.MAX_SAFE_INTEGER],int32:[-2147483648,2147483647],uint32:[0,4294967295],float32:[-340282346638528860000000000000000000000,340282346638528860000000000000000000000],float64:[-Number.MAX_VALUE,Number.MAX_VALUE]}))(),dn={int64:[BigInt("-9223372036854775808"),BigInt("9223372036854775807")],uint64:[BigInt(0),BigInt("18446744073709551615")]};function ge(e,t=0){if(e.aborted===!0)return!0;for(let r=t;r<e.issues.length;r++)if(e.issues[r]?.continue!==!0)return!0;return!1}function ti(e,t=0){if(e.aborted===!0)return!0;for(let r=t;r<e.issues.length;r++)if(e.issues[r]?.continue===!1)return!0;return!1}function ln(e,t){return t.map((r)=>{var n;return(n=r).path??(n.path=[]),r.path.unshift(e),r})}function ht(e){return typeof e==="string"?e:e?.message}function _n(e){let t=[];for(let r of e??[]){let n=r._zod.def;if(!/_(length|size)$|_equals$/.test(n.check))break;let s=n.maximum??n.length??n.size;if(s>=0)t.push([s,r])}return t}function Vt(e,t,r){var n;for(let s=t;s<e.length;s++)(n=e[s]).schema??(n.schema=r)}function Se(e,t,r){var n;let s=e.inst?._zod?.traits;if(s?.has("$ZodType"))if(s.has("$ZodCheck"))(n=e).schema??(n.schema=e.inst);else e.schema=e.inst;let o=e.schema!==e.inst?e.schema?._zod.def?.error:void 0,i=e.message?e.message:ht(e.inst?._zod.def?.error?.(e))??ht(o?.(e))??ht(t?.error?.(e))??ht(r.customError?.(e))??ht(r.localeError?.(e))??"Invalid input",c={};for(let a of Object.keys(e)){if(a==="inst"||a==="schema"||a==="continue"||a==="input"||a==="__proto__")continue;c[a]=e[a]}if(c.path??(c.path=[]),c.message=i,t?.reportInput)c.input=e.input;return c}var xl=/[\uD800-\uDBFF]/;function Zt(e){let t=e.length;if(!xl.test(e))return t;let r=t;for(let n=0;n<t-1;n++)if((e.charCodeAt(n)&64512)===55296&&(e.charCodeAt(n+1)&64512)===56320)r--,n++;return r}function qt(e){if(Array.isArray(e))return"array";if(typeof e==="string")return"string";return"unknown"}function ri(e){let t=typeof e;switch(t){case"number":return Number.isNaN(e)?"nan":"number";case"object":{if(e===null)return"null";if(Array.isArray(e))return"array";let r=e;if(r&&Object.getPrototypeOf(r)!==Object.prototype&&"constructor"in r&&r.constructor)return r.constructor.name}}return t}function Le(...e){let[t,r,n]=e;if(typeof t==="string")return{message:t,code:"custom",input:r,inst:n};return{...t}}function ni(e,t){for(let r in t){let n=Object.getOwnPropertyDescriptor(t,r);if(n.get)Object.defineProperty(e,r,{...n,enumerable:!1});else kl(e,r,n.value)}}function Ie(e,t,r,n=!0){return Object.defineProperty(e,t,{configurable:!0,writable:!0,enumerable:n,value:r}),r}function Yt(e,t,r){return Ie(e,t,r,!1)}function kl(e,t,r){Object.defineProperty(e,t,{configurable:!0,get(){return this==null?r:Ie(this,t,r.bind(this))},set(n){Ie(this,t,n)}})}var Qr,Te=!1,Pl={configurable:!0,get(){Te=!0;return}};function M(e,t,r){let n=Object.getPrototypeOf(e._zod);if(t in n&&Qr!==e._zod){Qr=void 0;return}Qr=e._zod,Object.defineProperty(n,t,{configurable:!0,get(){Object.defineProperty(this,t,Pl);let s=Te;Te=!1;try{let o=r(this);if(Te)delete this[t];else Object.defineProperty(this,t,{configurable:!0,writable:!0,value:o});return Te=Te||s,o}catch(o){throw delete this[t],Te=Te||s,o}},set(s){Object.defineProperty(this,t,{configurable:!0,writable:!0,value:s})}})}var $l="~constantCatch";function si(e){let t=()=>e;return t[$l]=!0,t}var oi;var En={value:void 0,enumerable:!1},ii="captureStackTrace"in Error?Error:null;function Fl(e){let t=ii;if(t){let r=t.stackTraceLimit;if(typeof r==="number"){try{t.stackTraceLimit=0}catch{return ii=null,new e}try{return new e}finally{t.stackTraceLimit=r}}}return new e}function N(e,t,r,n){let s={};function o(E){this.def=E,this.constr=l,this.traits=new Set}o.prototype=s;let i=r,c=i&&new WeakSet;function a(E,p){if(!E._zod){En.value=new o(p);try{Object.defineProperty(E,"_zod",En)}finally{En.value=void 0}}else if(E._zod.traits.has(e))return;if(E._zod.traits.add(e),t(E,p),c){let T=Object.getPrototypeOf(E),S=E._zod.constr.prototype,g=T;while(g&&g!==S)g=Object.getPrototypeOf(g);let C=g??T;if(!c.has(C))c.add(C),ni(C,i)}let h=l.prototype;for(let T in h){if(!Object.prototype.hasOwnProperty.call(h,T))continue;if(!(T in E))E[T]=h[T].bind(E)}}let d=n?.Parent??Object;class u extends d{}Object.defineProperty(u,"name",{value:e});function l(E){let p=n?.Parent?Fl(u):this;a(p,E);let h=p._zod.deferred;if(h){for(let S of h)S();p._zod.deferred=void 0}let T=globalThis.__zod_globalConfig?.postProcessor;if(T)T(p);return p}return Object.defineProperty(l,"init",{value:a}),Object.defineProperty(l,Symbol.hasInstance,{value:(E)=>{if(n?.Parent&&E instanceof n.Parent)return!0;return E?._zod?.traits?.has(e)}}),Object.defineProperty(l,"name",{value:e}),l}class ae extends Error{constructor(){super("Encountered Promise during synchronous parse. Use .parseAsync() instead.")}}class St extends Error{constructor(e){super(`Encountered unidirectional transform during encode: ${e}`);this.name="ZodEncodeError"}}(oi=globalThis).__zod_globalConfig??(oi.__zod_globalConfig={});var Ae=globalThis.__zod_globalConfig;function te(e){if(e)Object.assign(Ae,e);return Ae}function Bl(){let e=this._zod;return e.message??(e.message=JSON.stringify(e.def,gt,2)),e.message}function Hl(e){this._zod.message=e}var jl={get:Bl,set:Hl,enumerable:!0,configurable:!0},mn={value:void 0,enumerable:!1},ai=new WeakSet([Object.prototype,Error.prototype]),ci=(e,t)=>{e.name="$ZodError",mn.value=t,Object.defineProperty(e,"issues",mn),mn.value=void 0,Object.defineProperty(e,"message",jl);let r=Object.getPrototypeOf(e);if(!ai.has(r))ai.add(r),Object.defineProperty(r,"toString",{configurable:!0,enumerable:!1,get(){let n=()=>this.message;return Object.defineProperty(this,"toString",{value:n,configurable:!0,writable:!0}),n},set(n){Object.defineProperty(this,"toString",{value:n,configurable:!0,writable:!0})}})},ui=N("$ZodError",ci),sg=N("$ZodError",ci,void 0,{Parent:Error});function Wl(e,t,r){if(!Object.prototype.hasOwnProperty.call(e,t))if(t==="__proto__")Object.defineProperty(e,t,{value:r(),writable:!0,enumerable:!0,configurable:!0});else e[t]=r();return e[t]}function di(e,t=(r)=>r.message){let r={},n=[];for(let s of e.issues)if(s.path.length>0)Wl(r,s.path[0],()=>[]).push(t(s));else n.push(t(s));return{formErrors:n,fieldErrors:r}}function li(e,t=(r)=>r.message){let r={_errors:[]},n=(s,o=[])=>{for(let i of s.issues)if(i.code==="invalid_union"&&i.errors.length)i.errors.map((c)=>n({issues:c},[...o,...i.path]));else if(i.code==="invalid_key")n({issues:i.issues},[...o,...i.path]);else if(i.code==="invalid_element")n({issues:i.issues},[...o,...i.path]);else{let c=[...o,...i.path];if(c.length===0)r._errors.push(t(i));else{let a=r,d=0;while(d<c.length){let u=c[d],l=d===c.length-1;if(u==="_errors"){if(l)a._errors.push(t(i));d++;continue}if(!Object.prototype.hasOwnProperty.call(a,u))Object.defineProperty(a,u,{value:{_errors:[]},enumerable:!0,writable:!0,configurable:!0});let E=a[u];if(l)E._errors.push(t(i));a=E,d++}}}};return n(e),r}function Jt(e,t){return{callee:t?.callee??e,Err:t?.Err}}var Qt=(e)=>{let t=(r,n,s,o)=>{let i=s?{...s,async:!1}:{async:!1},c=r._zod.run({value:n,issues:[]},i);if(c instanceof Promise)throw new ae;if(c.issues.length){let a=new(o?.Err??e)(c.issues.map((d)=>Se(d,i,te())));throw nn(a,o?.callee??t),a}return c.value};return t};var er=(e)=>{let t=async(r,n,s,o)=>{let i=s?{...s,async:!0}:{async:!0},c=r._zod.run({value:n,issues:[]},i);if(c instanceof Promise)c=await c;if(c.issues.length){let a=new(o?.Err??e)(c.issues.map((d)=>Se(d,i,te())));throw nn(a,o?.callee??t),a}return c.value};return t};var tr=(e)=>(t,r,n)=>{let s=n?{...n,async:!1}:{async:!1},o=t._zod.run({value:r,issues:[]},s);if(o instanceof Promise)throw new ae;return o.issues.length?_i(e,o.issues,s):{success:!0,data:o.value}};function _i(e,t,r){let n;return{success:!1,get error(){if(!n)n=new e(t.map((s)=>Se(s,r,te()))),t=void 0,r=void 0;return n},set error(s){n=s,t=void 0,r=void 0}}}var rr=(e)=>async(t,r,n)=>{let s=n?{...n,async:!0}:{async:!0},o=t._zod.run({value:r,issues:[]},s);if(o instanceof Promise)o=await o;return o.issues.length?_i(e,o.issues,s):{success:!0,data:o.value}};var Gl=Symbol.for("zod.compile.invalid"),zl=Symbol.for("zod.compile.fallback"),fn=(e,t,r)=>{let n=e._zod.bag.validator;if(n!==void 0){if(n(t)!==Gl)return!0;if(n.definite===!0&&r===void 0)return!1}return Xl(e,t,r)};function Xl(e,t,r){let n=r?{...r,async:!1,abortEarly:!0}:{async:!1,abortEarly:!0},s=e._zod.bag.fallbackRun,o;if(s)n[zl]=!0,o=s({value:t,issues:[]},n);else o=e._zod.run({value:t,issues:[]},n);if(o instanceof Promise)throw new ae;return o.issues.length===0}var hn=async(e,t,r)=>{let n=r?{...r,async:!0,abortEarly:!0}:{async:!0,abortEarly:!0},s=e._zod.run({value:t,issues:[]},n);if(s instanceof Promise)s=await s;return s.issues.length===0},Ei=(e)=>{let t=Qt(e),r=(n,s,o,i)=>{let c=o?{...o,direction:"backward"}:{direction:"backward"};return t(n,s,c,Jt(r,i))};return r};var pi=(e)=>{let t=Qt(e),r=(n,s,o,i)=>t(n,s,o,Jt(r,i));return r};var mi=(e)=>{let t=er(e),r=async(n,s,o,i)=>{let c=o?{...o,direction:"backward"}:{direction:"backward"};return await t(n,s,c,Jt(r,i))};return r};var fi=(e)=>{let t=er(e),r=async(n,s,o,i)=>await t(n,s,o,Jt(r,i));return r};var hi=(e)=>(t,r,n)=>{let s=n?{...n,direction:"backward"}:{direction:"backward"};return tr(e)(t,r,s)};var Ti=(e)=>(t,r,n)=>tr(e)(t,r,n);var gi=(e)=>async(t,r,n)=>{let s=n?{...n,direction:"backward"}:{direction:"backward"};return rr(e)(t,r,s)};var Si=(e)=>async(t,r,n)=>rr(e)(t,r,n);var de=N("$ZodCheck",(e,t)=>{var r;e._zod??(e._zod={}),e._zod.def=t,(r=e._zod).onattach??(r.onattach=[])});var Tn=(e)=>{let t=e.value;return!Qo(t)&&t.length!==void 0};var Ai=N("$ZodCheckMaxLength",(e,t)=>{var r;de.init(e,t),(r=e._zod.def).when??(r.when=Tn),e._zod.check=(n)=>{let s=n.value,o=s.length;if((typeof s==="string"&&o>t.maximum?Zt(s):o)<=t.maximum)return;let c=qt(s);n.issues.push({origin:c,code:"too_big",maximum:t.maximum,inclusive:!0,input:s,inst:e,continue:!t.abort})}}),Ri=N("$ZodCheckMinLength",(e,t)=>{var r;de.init(e,t),(r=e._zod.def).when??(r.when=Tn),e._zod.check=(n)=>{let s=n.value,o=s.length;if((typeof s==="string"&&o>=t.minimum&&o<t.minimum*2?Zt(s):o)>=t.minimum)return;let c=qt(s);n.issues.push({origin:c,code:"too_small",minimum:t.minimum,inclusive:!0,input:s,inst:e,continue:!t.abort})}}),Ni=N("$ZodCheckLengthEquals",(e,t)=>{var r;de.init(e,t),(r=e._zod.def).when??(r.when=Tn),e._zod.check=(n)=>{let s=n.value,o=s.length,i=typeof s==="string"&&o>=t.length&&o<=t.length*2?Zt(s):o;if(i===t.length)return;let c=qt(s),a=i>t.length;n.issues.push({origin:c,...a?{code:"too_big",maximum:t.length}:{code:"too_small",minimum:t.length},inclusive:!0,exact:!0,input:n.value,inst:e,continue:!t.abort})}});var Oi=N("$ZodCheckOverwrite",(e,t)=>{de.init(e,t),e._zod.check=(r)=>{r.value=t.tx(r.value)}});var Ii={major:4,minor:6,patch:7};var B=N("$ZodType",(e,t)=>{var r;e??(e={}),e._zod.def=t,e._zod.bag=e._zod.bag||{},e._zod.version=Ii;let n=e._zod.def.checks,s=e._zod.traits.has("$ZodCheck")?[e,...n??[]]:n?.length?[...n]:[];for(let o of s)for(let i of o._zod.onattach)i(e);if(s.length===0)(r=e._zod).deferred??(r.deferred=[]),e._zod.deferred?.push(()=>{e._zod.run=e._zod.parse});else{let o=(c,a,d)=>{if(c.memo)return c;let u=ge(c),l;for(let E of a){if(E._zod.def.when){if(ti(c))continue;if(!E._zod.def.when(c))continue}else if(u)continue;let p=c.issues.length,h=E._zod.check(c);if(h instanceof Promise&&d?.async===!1)throw new ae;if(l||h instanceof Promise)l=(l??Promise.resolve()).then(async()=>{if(await h,c.issues.length===p)return;if(Vt(c.issues,p,e),!u)u=ge(c,p)});else{if(c.issues.length===p)continue;if(Vt(c.issues,p,e),!u)u=ge(c,p)}}if(l)return l.then(()=>c);return c},i=(c,a,d)=>{if(ge(c))return c.aborted=!0,c;let u=o(a,s,d);if(u instanceof Promise){if(d.async===!1)throw new ae;return u.then((l)=>e._zod.parse(l,d))}return e._zod.parse(u,d)};e._zod.run=(c,a)=>{if(a.skipChecks)return e._zod.parse(c,a);if(a.direction==="backward"){let u=e._zod.parse({value:c.value,issues:[]},{...a,skipChecks:!0});if(u instanceof Promise)return u.then((l)=>i(l,c,a));return i(u,c,a)}let d=e._zod.parse(c,a);if(d instanceof Promise){if(a.async===!1)throw new ae;return d.then((u)=>o(u,s,a))}return o(d,s,a)}}},{get "~standard"(){return Yt(this,"~standard",Sn(this))},set "~standard"(e){Ie(this,"~standard",e)}}),ki=(e,t)=>e.issues.length?{issues:e.issues.map((r)=>Se(r,t,te()))}:{value:e.value};async function Kl(e,t){let r={async:!0};return ki(await e._zod.run({value:t,issues:[]},r),r)}function Sn(e){return{validate:(t)=>{let r={async:!1};try{let n=e._zod.run({value:t,issues:[]},r);if(!(n instanceof Promise))return ki(n,r)}catch(n){}return Kl(e,t)},vendor:"zod",version:1}}function Vl(e,t){let r=_n(e._zod.def.checks);if(!r.length)return;let n=Math.min(...r.map((o)=>o[0])),s=e._zod.parse;e._zod.parse=(o,i)=>{let c=t(o.value);if(c>n&&!i?.skipChecks&&i?.direction!=="backward"){for(let[a,d]of _n(e._zod.def.checks))if(c>a&&d._zod.def.when(o)){let u=o.issues.length;return d._zod.check(o),o.issues[u].continue=!1,Vt(o.issues,u,e),o}}return s(o,i)}}var Zl=(e)=>Array.isArray(e)?e.length:-1;function Li(e,t,r){if(e.issues.length)t.issues.push(...ln(r,e.issues));t.value[r]=e.value}var Pi=N("$ZodArray",(e,t)=>{B.init(e,t);let r=Ae.memoizer;r?.attach(e),e._zod.parse=(n,s)=>{let o=n.value;if(!Array.isArray(o))return n.issues.push({expected:"array",code:"invalid_type",input:o,inst:e}),n;n.value=r?r.alloc(e,n,Array(o.length),s):Array(o.length);let i=[],c=s?.abortEarly;for(let a=0;a<o.length;a++){let d=o[a],u=t.element._zod.run({value:d,issues:[]},s);if(u instanceof Promise)i.push(u.then((l)=>Li(l,n,a)));else if(Li(u,n,a),c&&u.issues.length!==0&&ge(u))break}if(i.length)return Promise.all(i).then(()=>n);return n},Vl(e,Zl)});function Ci(e,t,r,n){for(let o of e)if(o.issues.length===0)return t.value=o.value,t;let s=e.filter((o)=>!ge(o));if(s.length===1)return t.value=s[0].value,s[0];return t.issues.push({code:"invalid_union",input:t.value,inst:r,errors:e.map((o)=>o.issues.map((i)=>Se(i,n,te())))}),t}var $i=N("$ZodUnion",(e,t)=>{B.init(e,t),M(e,"optin",(n)=>n.def.options.some((s)=>s._zod.optin==="defaulted")?"defaulted":n.def.options.some((s)=>s._zod.optin!==void 0)?"optional":void 0),M(e,"optout",(n)=>n.def.options.some((s)=>s._zod.optout==="optional")?"optional":void 0),M(e,"values",(n)=>{if(n.def.options.every((s)=>s._zod.values))return new Set(n.def.options.flatMap((s)=>Array.from(s._zod.values)));return}),M(e,"pattern",(n)=>{if(n.def.options.every((s)=>s._zod.pattern)){let s=n.def.options.map((o)=>o._zod.pattern);return new RegExp(`^(${s.map((o)=>Xt(o.source)).join("|")})$`)}return});let r=t.options.length===1?t.options[0]._zod.run:null;e._zod.parse=(n,s)=>{if(r)return r(n,s);let o=!1,i=[];for(let c of t.options){let a=c._zod.run({value:n.value,issues:[]},s);if(a instanceof Promise)i.push(a),o=!0;else{if(a.issues.length===0)return a;i.push(a)}}if(!o)return Ci(i,n,e,s);return Promise.all(i).then((c)=>Ci(c,n,e,s))}});var Fi=N("$ZodIntersection",(e,t)=>{B.init(e,t),e._zod.parse=(r,n)=>{let s=r.value,o=t.left._zod.run({value:s,issues:[]},n),i=t.right._zod.run({value:s,issues:[]},n);if(o instanceof Promise||i instanceof Promise)return Promise.all([o,i]).then(([a,d])=>yi(r,a,d));return yi(r,o,i)}});function gn(e,t){if(e===t)return{valid:!0,data:e};if(e instanceof Date&&t instanceof Date&&+e===+t)return{valid:!0,data:e};if(Kt(e)&&Kt(t)){let r=Object.keys(t),n=Object.keys(e).filter((o)=>r.indexOf(o)!==-1),s={...e,...t};if(Object.prototype.hasOwnProperty.call(s,"__proto__"))delete s.__proto__;for(let o of n){if(o==="__proto__")continue;let i=gn(e[o],t[o]);if(!i.valid)return{valid:!1,mergeErrorPath:[o,...i.mergeErrorPath]};s[o]=i.data}return{valid:!0,data:s}}if(Array.isArray(e)&&Array.isArray(t)){if(e.length!==t.length)return{valid:!1,mergeErrorPath:[]};let r=[];for(let n=0;n<e.length;n++){let s=e[n],o=t[n],i=gn(s,o);if(!i.valid)return{valid:!1,mergeErrorPath:[n,...i.mergeErrorPath]};r.push(i.data)}return{valid:!0,data:r}}return{valid:!1,mergeErrorPath:[]}}function yi(e,t,r){let n=new Map,s,o=new Map,i=(d,u)=>{let l;if(d.code==="unrecognized_keys"&&!d.path?.length)s??(s=d),l=d.keys;else if(d.code==="invalid_key"&&d.origin==="record"&&d.path?.length===1){let E=String(d.path[0]);if(!o.has(E))o.set(E,d);l=[E]}else return!1;for(let E of l){if(!n.has(E))n.set(E,{});n.get(E)[u]=!0}return!0};for(let d of t.issues)if(!i(d,"l"))e.issues.push(d);for(let d of r.issues)if(!i(d,"r"))e.issues.push(d);let c=[...n].filter(([,d])=>d.l&&d.r).map(([d])=>d);if(c.length){let d=s?c.filter((u)=>s.keys.includes(u)):[];if(d.length)e.issues.push({...s,keys:d});for(let u of c)if(!d.includes(u)&&o.has(u))e.issues.push(o.get(u))}let a=gn(t.value,r.value);if(!a.valid){if(ge(e))return e;throw Error(`Unmergable intersection. Error path: ${JSON.stringify(a.mergeErrorPath)}`)}return e.value=a.data,e}var Bi=N("$ZodEnum",(e,t)=>{B.init(e,t);let r=Tt(t.entries),n=new Set(r);e._zod.values=n,M(e,"pattern",(s)=>{let o=Tt(s.def.entries).filter((i)=>ei.has(typeof i));return new RegExp(o.length?`^(${o.map((i)=>on(i.toString())).join("|")})$`:"^[^\\s\\S]$")}),e._zod.parse=(s,o)=>{let i=s.value;if(n.has(i))return s;return s.issues.push({code:"invalid_value",values:r,input:i,inst:e}),s}});var Hi=N("$ZodTransform",(e,t)=>{B.init(e,t),e._zod.optin="optional",Ae.memoizer?.guard(e),e._zod.parse=(r,n)=>{if(n.direction==="backward")throw new St(e.constructor.name);let s=t.transform(r.value,r);if(n.async)return(s instanceof Promise?s:Promise.resolve(s)).then((i)=>(r.value=i,r));if(s instanceof Promise)throw new ae;return r.value=s,r}});function Di(e,t){return e.value=t.issues.length?void 0:t.value,e}var An=N("$ZodOptional",(e,t)=>{B.init(e,t),M(e,"optin",(r)=>r.def.innerType._zod.optin==="defaulted"?"defaulted":"optional"),e._zod.optout="optional",M(e,"values",(r)=>{let n=r.def.innerType._zod.values;return n?new Set([...n,void 0]):void 0}),M(e,"pattern",(r)=>{let n=r.def.innerType._zod.pattern;return n?new RegExp(`^(${Xt(n.source)})?$`):void 0}),e._zod.parse=(r,n)=>{if(r.value===void 0){if(t.innerType._zod.optin!=="defaulted")return r;let s=t.innerType._zod.run({value:r.value,issues:[]},n);if(s instanceof Promise)return s.then((o)=>Di(r,o));return Di(r,s)}return t.innerType._zod.run(r,n)}}),ji=N("$ZodExactOptional",(e,t)=>{An.init(e,t),M(e,"values",(r)=>r.def.innerType._zod.values),M(e,"pattern",(r)=>r.def.innerType._zod.pattern),e._zod.parse=(r,n)=>t.innerType._zod.run(r,n)}),Wi=N("$ZodNullable",(e,t)=>{B.init(e,t),M(e,"optin",(r)=>r.def.innerType._zod.optin),M(e,"optout",(r)=>r.def.innerType._zod.optout),M(e,"pattern",(r)=>{let n=r.def.innerType._zod.pattern;return n?new RegExp(`^(${Xt(n.source)}|null)$`):void 0}),M(e,"values",(r)=>r.def.innerType._zod.values?new Set([...r.def.innerType._zod.values,null]):void 0),e._zod.parse=(r,n)=>{if(r.value===null)return r;return t.innerType._zod.run(r,n)}}),Gi=N("$ZodDefault",(e,t)=>{B.init(e,t),e._zod.optin="defaulted",M(e,"values",(r)=>r.def.innerType._zod.values),e._zod.parse=(r,n)=>{if(n.direction==="backward")return t.innerType._zod.run(r,n);if(r.value===void 0)return r.value=t.defaultValue,r;let s=t.innerType._zod.run(r,n);if(s instanceof Promise)return s.then((o)=>vi(o,t));return vi(s,t)}});function vi(e,t){if(e.value===void 0)e.value=t.defaultValue;return e}var zi=N("$ZodPrefault",(e,t)=>{B.init(e,t),e._zod.optin="defaulted",M(e,"values",(r)=>r.def.innerType._zod.values),e._zod.parse=(r,n)=>{if(n.direction==="backward")return t.innerType._zod.run(r,n);if(r.value===void 0)r.value=t.defaultValue;return t.innerType._zod.run(r,n)}}),Xi=N("$ZodNonOptional",(e,t)=>{B.init(e,t),M(e,"values",(r)=>{let n=r.def.innerType._zod.values;return n?new Set([...n].filter((s)=>s!==void 0)):void 0}),e._zod.parse=(r,n)=>{let s=t.innerType._zod.run(r,n);if(s instanceof Promise)return s.then((o)=>Mi(o,e));return Mi(s,e)}});function Mi(e,t){if(!e.issues.length&&e.value===void 0)e.issues.push({code:"invalid_type",expected:"nonoptional",input:e.value,inst:t});return e}function Ui(e,t,r,n){if(!t.issues.length){if(e.value=t.value,t.memo)e.memo=!0;return e}return e.value=r.catchValue({...t,value:e.value,error:{issues:t.issues.map((s)=>Se(s,n,te()))},input:e.value}),e}var Ki=N("$ZodCatch",(e,t)=>{B.init(e,t),M(e,"optin",(r)=>r.def.innerType._zod.optin==="defaulted"?"defaulted":"optional"),M(e,"optout",(r)=>r.def.innerType._zod.optout),M(e,"values",(r)=>r.def.innerType._zod.values),e._zod.parse=(r,n)=>{if(n.direction==="backward")return t.innerType._zod.run(r,n);let s=t.innerType._zod.run({value:r.value,issues:[]},n);if(s instanceof Promise)return s.then((o)=>Ui(r,o,t,n));return Ui(r,s,t,n)}});var Vi=N("$ZodPipe",(e,t)=>{B.init(e,t),M(e,"values",(r)=>r.def.in._zod.values),M(e,"optin",(r)=>r.def.in._zod.optin),M(e,"optout",(r)=>r.def.out._zod.optout),M(e,"propValues",(r)=>r.def.in._zod.propValues),e._zod.parse=(r,n)=>{if(n.direction==="backward"){let o=t.out._zod.run(r,n);if(o instanceof Promise)return o.then((i)=>nr(i,t.in,n));return nr(o,t.in,n)}let s=t.in._zod.run(r,n);if(s instanceof Promise)return s.then((o)=>nr(o,t.out,n));return nr(s,t.out,n)}});function nr(e,t,r){if(e.issues.some((n)=>n.code!=="unrecognized_keys"))return e.aborted=!0,e;return t._zod.run({value:e.value,issues:e.issues},r)}var Zi=N("$ZodReadonly",(e,t)=>{B.init(e,t),M(e,"propValues",(r)=>r.def.innerType._zod.propValues),M(e,"values",(r)=>r.def.innerType._zod.values),M(e,"optin",(r)=>r.def.innerType?._zod?.optin),M(e,"optout",(r)=>r.def.innerType?._zod?.optout),e._zod.parse=(r,n)=>{if(n.direction==="backward")return t.innerType._zod.run(r,n);let s=t.innerType._zod.run(r,n);if(s instanceof Promise)return s.then(wi);return wi(s)}});function wi(e){if(!e.memo)e.value=Object.freeze(e.value);return e}var qi=N("$ZodCustom",(e,t)=>{de.init(e,t),B.init(e,t),e._zod.parse=(r,n)=>r,e._zod.check=(r)=>{let n=r.value,s=t.fn(n);if(s instanceof Promise)return s.then((o)=>xi(o,r,n,e));xi(s,r,n,e);return}});function xi(e,t,r,n){if(!e){let s={code:"custom",input:r,inst:n,path:[...n._zod.def.path??[]],continue:!n._zod.def.abort};if(n._zod.def.params)s.params=n._zod.def.params;t.issues.push(Le(s))}}class Ji extends Error{constructor(){super("Cannot parse a reference cycle that closes through a transform");this.name="ZodCyclicError"}}var Nn="~memo",Yi=[];function Qi(e){return e!==null&&typeof e==="object"}function Rn(e){return e.map((t)=>t.path?{...t,path:t.path.slice()}:{...t})}var ea=new WeakMap,At=0,ir=1,Rt=2;function ar(e,t,r){let n=ea.get(e);if(n!==void 0)return n?Rt:At;if(t.has(e))return Rt;t.add(e);let s=At,o=(u)=>{if(s!==Rt&&u?._zod){let l=ar(u,t,r);if(l>s)s=l}},i=(u,l)=>{let E=At;for(let p of Reflect.ownKeys(u)){let h=Object.getOwnPropertyDescriptor(u,p);if(l&&!h.enumerable)continue;let T=h.get?ir:h.value?._zod?ar(h.value,t,r):At;if(T>E)E=T}return E},c=(u)=>{if(u>s)s=u},a=e._zod.def,d=a.type;switch(d){case"object":{let u=rn(a);c(u?i(u,!0):ir),o(a.catchall);break}case"array":o(a.element);break;case"tuple":for(let u of a.items)o(u);o(a.rest);break;case"record":case"map":o(a.keyType),o(a.valueType);break;case"set":o(a.valueType);break;case"union":for(let u of a.options)o(u);break;case"intersection":o(a.left),o(a.right);break;case"optional":case"nullable":case"default":case"prefault":case"catch":case"readonly":case"nonoptional":case"promise":case"success":o(a.innerType);break;case"pipe":o(a.in),o(a.out);break;case"function":o(a.input),o(a.output);break;case"lazy":{let u=a._cachedInner??(r?e._zod.innerType:void 0);c(u?ar(u,t,!1):ir);break}case"template_literal":case"string":case"number":case"int":case"boolean":case"bigint":case"symbol":case"undefined":case"null":case"void":case"never":case"any":case"unknown":case"date":case"nan":case"enum":case"literal":case"file":case"transform":case"custom":break;default:for(let u in a){let l=Object.getOwnPropertyDescriptor(a,u);if(!l||l.get)continue;let E=l.value;if(!E||typeof E!=="object")continue;if(E._zod)o(E);else if(Array.isArray(E))for(let p of E)o(p)}}return t.delete(e),ql(e,s)}function ql(e,t){if(t!==ir)ea.set(e,t===Rt);return t}function Yl(e,t){let r=e.buckets.get(t);if(!r)r=new WeakMap,e.buckets.set(t,r);return r}var sr,or=[],Jl={alloc(e,t,r){let n=sr;if(!n)return r;sr=void 0;let s={value:r,issues:null};return n.set(t.value,s),or.push(s),r},guard(e){var t;(t=e._zod).deferred??(t.deferred=[]),e._zod.deferred.push(()=>{let r=e._zod.parse,n=(s,o)=>{if(o.direction!=="backward"&&Ql(o,s.value))throw new Ji;return r(s,o)};if(e._zod.parse=n,e._zod.run===r)e._zod.run=n})},attach(e){var t;let r,n=!1,s,o;(t=e._zod).deferred??(t.deferred=[]),e._zod.deferred.push(()=>{let i=e._zod.parse,c=(a,d)=>{if(r===void 0){let g=ar(e,new Set,!1);if(g===At){if(e._zod.parse=i,e._zod.run===c)e._zod.run=i;return i(a,d)}if(g===Rt||n)r=!0;else n=!0}let u=a.value;if(!Qi(u))return i(a,d);let l=d[Nn];if(!l)l={buckets:new WeakMap,backEdges:void 0},d[Nn]=l;let E;if(s===d)E=o;else E=Yl(l,e),s=d,o=E;let p=E.get(u);if(p){if(a.value=p.value,p.issues){if(p.issues.length)a.issues.push(...Rn(p.issues))}else a.memo=!0,l.backEdges??(l.backEdges=new WeakSet),l.backEdges.add(p.value);return a}sr=E;let h=or.length,T=i(a,d);sr=void 0;let S=or.length>h?or.pop():void 0;if(T instanceof Promise)return T.then((g)=>{if(S)S.issues=g.issues.length?Rn(g.issues):Yi;return g});if(S)S.issues=T.issues.length?Rn(T.issues):Yi;return T};if(e._zod.parse=c,e._zod.run===i)e._zod.run=c})}};function ta(){return Jl}function Ql(e,t){let r=e[Nn]?.backEdges;return r!==void 0&&Qi(t)&&r.has(t)}var e_=()=>{let e={string:{unit:"characters",verb:"to have"},file:{unit:"bytes",verb:"to have"},array:{unit:"items",verb:"to have"},set:{unit:"items",verb:"to have"},map:{unit:"entries",verb:"to have"}};function t(o){return e[o]??null}let r={regex:"input",email:"email address",url:"URL",emoji:"emoji",uuid:"UUID",uuidv4:"UUIDv4",uuidv6:"UUIDv6",nanoid:"nanoid",guid:"GUID",cuid:"cuid",cuid2:"cuid2",ulid:"ULID",xid:"XID",ksuid:"KSUID",datetime:"ISO datetime",date:"ISO date",time:"ISO time",duration:"ISO duration",ipv4:"IPv4 address",ipv6:"IPv6 address",mac:"MAC address",cidrv4:"IPv4 range",cidrv6:"IPv6 range",base64:"base64-encoded string",base64url:"base64url-encoded string",json_string:"JSON string",e164:"E.164 number",currency_code:"currency code",credit_card:"credit card number",iban:"IBAN",jwt:"JWT",template_literal:"input"},n={nan:"NaN"};function s(o,i){if(o==="number"&&typeof i==="number"&&!Number.isFinite(i))return String(i);return n[o]??o}return(o)=>{switch(o.code){case"invalid_type":{let i=s(o.expected),c=ri(o.input),a=s(c,o.input);return`Invalid input: expected ${i}, received ${a}`}case"invalid_value":if(o.values.length===1)return`Invalid input: expected ${cn(o.values[0])}`;return`Invalid option: expected one of ${tn(o.values,"|")}`;case"too_big":{let i=o.exact?"exactly ":o.inclusive?"<=":"<",c=t(o.origin);if(c)return`Too big: expected ${o.origin??"value"} to have ${i}${o.maximum.toString()} ${c.unit??"elements"}`;return`Too big: expected ${o.origin??"value"} to be ${i}${o.maximum.toString()}`}case"too_small":{let i=o.exact?"exactly ":o.inclusive?">=":">",c=t(o.origin);if(c)return`Too small: expected ${o.origin} to have ${i}${o.minimum.toString()} ${c.unit}`;return`Too small: expected ${o.origin} to be ${i}${o.minimum.toString()}`}case"invalid_format":{let i=o;if(i.format==="starts_with")return`Invalid string: must start with "${i.prefix}"`;if(i.format==="ends_with")return`Invalid string: must end with "${i.suffix}"`;if(i.format==="includes")return`Invalid string: must include "${i.includes}"`;if(i.format==="regex")return`Invalid string: must match pattern ${i.pattern}`;return`Invalid ${r[i.format]??o.format}`}case"not_multiple_of":return`Invalid number: must be a multiple of ${o.divisor}`;case"unrecognized_keys":return`Unrecognized key${o.keys.length>1?"s":""}: ${tn(o.keys,", ")}`;case"invalid_key":return`Invalid key in ${o.origin}`;case"invalid_union":if(o.options&&Array.isArray(o.options)&&o.options.length>0)return`Invalid discriminator value. Expected ${o.options.map((c)=>`'${c}'`).join(" | ")}`;if(o.inclusive===!1)return"Invalid input: more than one option matched";return"Invalid input";case"invalid_element":return`Invalid value in ${o.origin}`;default:return"Invalid input"}}};function On(){return{localeError:e_()}}var ra;class na{constructor(){this._map=new WeakMap,this._idmap=new Map}add(e,...t){let r=t[0];if(this._map.set(e,r),r&&typeof r==="object"&&"id"in r)this._idmap.set(r.id,e);return this}clear(){return this._map=new WeakMap,this._idmap=new Map,this}remove(e){let t=this._map.get(e);if(t&&typeof t==="object"&&"id"in t)this._idmap.delete(t.id);return this._map.delete(e),this}get(e){let t=e._zod.parent;if(t){let r={...this.get(t)??{}};delete r.id;let n={...r,...this._map.get(e)};return Object.keys(n).length?n:void 0}return this._map.get(e)}has(e){return this._map.has(e)}}function t_(){return new na}(ra=globalThis).__zod_globalRegistry??(ra.__zod_globalRegistry=t_());var Ce=globalThis.__zod_globalRegistry;function bn(e,t){return new Ai({check:"max_length",...q(t),maximum:e})}function cr(e,t){return new Ri({check:"min_length",...q(t),minimum:e})}function In(e,t){return new Ni({check:"length_equals",...q(t),length:e})}function Ln(e){return new Oi({check:"overwrite",tx:e})}function sa(e,t,r){return new e({type:"array",element:t,...q(r)})}function oa(e,t,r){return new e({type:"custom",check:"custom",fn:t,...q(r)})}function ia(e,t){let r=r_((n)=>(n.addIssue=(s)=>{if(typeof s==="string")n.issues.push(Le(s,n.value,r._zod.def));else{let o=s;if(o.fatal)o.continue=!1;if(o.code??(o.code="custom"),!("input"in o))o.input=n.value;o.inst??(o.inst=r),o.continue??(o.continue=!r._zod.def.abort),n.issues.push(Le(o))}},e(n.value,n)),t);return r}function r_(e,t){let r=new de({check:"custom",...q(t)});return r._zod.check=e,r}function Nt(e,...t){for(let r of t)for(let n of Reflect.ownKeys(r))if(Object.prototype.propertyIsEnumerable.call(r,n))je(e,n,r[n]);return e}function yn(e){let t=e?.target??"draft-2020-12";if(t==="draft-4")t="draft-04";if(t==="draft-7")t="draft-07";return{processors:e.processors??{},metadataRegistry:e?.metadata??Ce,target:t,unrepresentable:e?.unrepresentable??"throw",override:e?.override??(()=>{}),io:e?.io??"output",counter:0,seen:new Map,sharedDefsExtractedFor:void 0,sharedEmitDoneFor:void 0,cycles:e?.cycles??"ref",reused:e?.reused??"inline",intersections:[],deferred:[],external:e?.external??void 0}}function bt(e,t,r,n,s){let o=typeof t.unrepresentable==="function"?t.unrepresentable({zodSchema:e,path:n.path,message:s}):t.unrepresentable;if(o==="any")return!1;if(o===void 0||o==="throw")throw Error(s);return Object.assign(r,o),!0}function H(e,t,r={path:[],schemaPath:[]}){var n;let s=e._zod.def,o=t.seen.get(e);if(o){if(o.count++,r.schemaPath.includes(e))o.cycle=r.path;return o.schema}let i={schema:{},count:1,cycle:void 0,path:r.path};t.seen.set(e,i),t.sharedDefsExtractedFor=void 0,t.sharedEmitDoneFor=void 0;let c=e._zod.toJSONSchema?.();if(c)i.schema=c;else{let u={...r,schemaPath:[...r.schemaPath,e],path:r.path};if(e._zod.processJSONSchema)e._zod.processJSONSchema(t,i.schema,u);else{let E=i.schema,p=t.processors[s.type];if(!p)throw Error(`[toJSONSchema]: Non-representable type encountered: ${s.type}`);p(e,t,E,u)}let l=e._zod.parent;if(l){if(!i.ref)i.ref=l;H(l,t,u),t.seen.get(l).isParent=!0}}let a=t.metadataRegistry.get(e);if(a)Nt(i.schema,a);if(t.io==="input"&&j(e))delete i.schema.examples,delete i.schema.default;if(t.io==="input"&&"_prefault"in i.schema)(n=i.schema).default??(n.default=i.schema._prefault);return delete i.schema._prefault,t.seen.get(e).schema}function aa(e){return e.replace(/~/g,"~0").replace(/\//g,"~1")}function Dn(e,t){let r=e.seen.get(t);if(!r)throw Error("Unprocessed schema. This is a bug in Zod.");if(e.external&&e.sharedDefsExtractedFor===e.external)return;let n=new Map;for(let i of e.seen.entries()){let c=e.metadataRegistry.get(i[0])?.id;if(c){let a=n.get(c);if(a&&a!==i[0])throw Error(`Duplicate schema id "${c}" detected during JSON Schema conversion. Two different schemas cannot share the same id when converted together.`);n.set(c,i[0])}}let s=(i)=>{let c=e.target==="draft-2020-12"?"$defs":"definitions";if(e.external){let l=e.external.registry.get(i[0])?.id,E=e.external.uri??((h)=>h);if(l)return{ref:E(l)};let p=i[1].defId??i[1].schema.id??`schema${e.counter++}`;return i[1].defId=p,{defId:p,ref:`${E("__shared")}#/${c}/${aa(p)}`}}let a="#",d=`${a}/${c}/`;if(i[1]===r&&!i[1].schema.id)return{ref:a};let u=i[1].schema.id??`__schema${e.counter++}`;return{defId:u,ref:d+aa(u)}},o=(i)=>{if(i[1].schema.$ref)return;let c=i[1],{ref:a,defId:d}=s(i);if(c.def={...c.schema},d)c.defId=d;let u=c.schema;for(let l in u)delete u[l];u.$ref=a};if(e.cycles==="throw")for(let i of e.seen.entries()){let c=i[1];if(c.cycle)throw Error(`Cycle detected: #/${c.cycle?.join("/")}/<root>

Set the \`cycles\` parameter to \`"ref"\` to resolve cyclical schemas with defs.`)}for(let i of e.seen.entries()){let c=i[1];if(t===i[0]){o(i);continue}if(e.external){let d=e.external.registry.get(i[0])?.id;if(t!==i[0]&&d){o(i);continue}}if(e.metadataRegistry.get(i[0])?.id){o(i);continue}if(c.cycle){o(i);continue}if(c.count>1){if(e.reused==="ref")o(i)}}if(e.external)e.sharedDefsExtractedFor=e.external}function da(e){let t=e.anyOf;if(!Array.isArray(t)||t.length===0||e.type!==void 0)return;let r=[];for(let n of t){if(!n||typeof n!=="object")return;da(n);let s=Object.keys(n);if(s.length!==1||s[0]!=="type")return;let o=n.type;for(let i of Array.isArray(o)?o:[o]){if(typeof i!=="string")return;if(!r.includes(i))r.push(i)}}delete e.anyOf,e.type=r.length===1?r[0]:r}var la=new Set(["type","properties","required","additionalProperties"]),ca=["oneOf","anyOf"];function ua(e){let t=e.additionalProperties;if(t===void 0||t===!1||typeof t!=="object"||t===null)return null;return Object.keys(t).length?t:null}function Cn(e){let t=[];for(let o of e){if(typeof o!=="object"||o.type!=="object")return null;for(let i in o)if(!la.has(i))return null;t.push(o)}let r={},n=new Set;for(let o of t){for(let i in o.properties){if(Object.prototype.hasOwnProperty.call(r,i))continue;let c=[];for(let d of t){let u=d.properties?.[i]??ua(d);if(u===null||u===void 0)continue;if(!c.some((l)=>JSON.stringify(l)===JSON.stringify(u)))c.push(u)}let a=c.length===1?c[0]:Cn(c)??{allOf:c};je(r,i,a)}for(let i of o.required??[])n.add(i)}let s={type:"object",properties:r};if(n.size)s.required=[...n];if(t.every((o)=>o.additionalProperties===!1))s.additionalProperties=!1;else{let o=[];for(let i of t){let c=ua(i);if(c&&!o.some((a)=>JSON.stringify(a)===JSON.stringify(c)))o.push(c)}if(o.length===1)s.additionalProperties=o[0];else if(o.length>1)s.additionalProperties={allOf:o}}return s}function n_(e){let t=e.allOf;if(!Array.isArray(t)||t.length<2)return;for(let s of la)if(s in e)return;let r=t.filter((s)=>ca.some((o)=>Array.isArray(s[o]))),n=null;if(!r.length)n=Cn(t);else{let s=r[0],o=ca.find((a)=>Array.isArray(s[a]));if(Object.keys(s).length!==1)return;let i=t.filter((a)=>a!==s),c=s[o].map((a)=>Cn([...i,a]));if(c.some((a)=>!a))return;n={[o]:c}}if(!n)return;delete e.allOf,Nt(e,n)}function vn(e,t){let r=e.seen.get(t);if(!r)throw Error("Unprocessed schema. This is a bug in Zod.");let n=(c)=>{let a=e.seen.get(c);if(a.ref===null)return;let d=a.def??a.schema,u={...d},l=a.ref;if(a.ref=null,l){n(l);let p=e.seen.get(l),h=p.schema;if(h.$ref&&(e.target==="draft-07"||e.target==="draft-04"||e.target==="openapi-3.0"))d.allOf=d.allOf??[],d.allOf.push(h);else Nt(d,h);if(Nt(d,u),c._zod.parent===l)for(let S in d){if(S==="$ref"||S==="allOf")continue;if(!(S in u))delete d[S]}if(h.$ref&&p.def)for(let S in d){if(S==="$ref"||S==="allOf")continue;if(S in p.def&&JSON.stringify(d[S])===JSON.stringify(p.def[S]))delete d[S]}}let E=c._zod.parent;if(E&&E!==l){n(E);let p=e.seen.get(E);if(p?.schema.$ref){if(d.$ref=p.schema.$ref,p.def)for(let h in d){if(h==="$ref"||h==="allOf")continue;if(h in p.def&&JSON.stringify(d[h])===JSON.stringify(p.def[h]))delete d[h]}}}e.override({zodSchema:c,jsonSchema:d,path:a.path??[]})};if(!e.external||e.sharedEmitDoneFor!==e.external){for(let c of[...e.seen.entries()].reverse())n(c[0]);if(e.target!=="openapi-3.0")for(let c of e.seen.entries())da(c[1].def??c[1].schema);for(let c of e.deferred)c();if(e.intersections.length){let c=new Map;for(let a of e.seen.values())for(let d of[a.schema,a.def]){let u=d?.allOf;if(!Array.isArray(u))continue;let l=c.get(u);if(l)l.push(d);else c.set(u,[d])}for(let a of e.intersections)for(let d of c.get(a)??[])n_(d)}}let s={};if(e.target==="draft-2020-12")s.$schema="https://json-schema.org/draft/2020-12/schema";else if(e.target==="draft-07")s.$schema="http://json-schema.org/draft-07/schema#";else if(e.target==="draft-04")s.$schema="http://json-schema.org/draft-04/schema#";else if(e.target==="openapi-3.0");if(e.external?.uri){let c=e.external.registry.get(t)?.id;if(!c)throw Error("Schema is missing an `id` property");s.$id=e.external.uri(c)}Nt(s,r.defId?r.schema:r.def??r.schema);let o=e.metadataRegistry.get(t)?.id;if(o!==void 0&&s.id===o)delete s.id;let i=e.external?.defs??{};if(!e.external||e.sharedEmitDoneFor!==e.external)for(let c of e.seen.entries()){let a=c[1];if(a.def&&a.defId){if(a.def.id===a.defId)delete a.def.id;je(i,a.defId,a.def)}}if(e.external)e.sharedEmitDoneFor=e.external;if(e.external);else if(Object.keys(i).length>0)if(e.target==="draft-2020-12")s.$defs=i;else s.definitions=i;try{let c=JSON.parse(JSON.stringify(s));return Object.defineProperty(c,"~standard",{value:{...t["~standard"],jsonSchema:{input:Ot(t,"input",e.processors),output:Ot(t,"output",e.processors)}},enumerable:!1,writable:!1}),c}catch(c){throw Error("Error converting schema to JSON.")}}function j(e,t){let r=t??{seen:new Set};if(r.seen.has(e))return!1;r.seen.add(e);let n=e._zod.def;if(n.type==="transform")return!0;if(n.type==="array")return j(n.element,r);if(n.type==="set")return j(n.valueType,r);if(n.type==="lazy")return j(n.getter(),r);if(n.type==="promise"||n.type==="optional"||n.type==="nonoptional"||n.type==="nullable"||n.type==="readonly"||n.type==="default"||n.type==="prefault"||n.type==="catch")return j(n.innerType,r);if(n.type==="intersection")return j(n.left,r)||j(n.right,r);if(n.type==="record"||n.type==="map")return j(n.keyType,r)||j(n.valueType,r);if(n.type==="pipe"){if(e._zod.traits.has("$ZodCodec"))return!0;return j(n.in,r)||j(n.out,r)}if(n.type==="object"){for(let s in n.shape)if(j(n.shape[s],r))return!0;return!1}if(n.type==="union"){for(let s of n.options)if(j(s,r))return!0;return!1}if(n.type==="tuple"){for(let s of n.items)if(j(s,r))return!0;if(n.rest&&j(n.rest,r))return!0;return!1}return!1}var _a=(e,t={})=>(r)=>{let n=yn({...r,processors:t});return H(e,n),Dn(n,e),vn(n,e)},Ot=(e,t,r={})=>(n)=>{let{libraryOptions:s,target:o}=n??{},i=yn({...s??{},target:o,io:t,processors:r});return H(e,i),Dn(i,e),vn(i,e)};var We=(e,t,r)=>{if(e[t]===void 0||r>e[t])e[t]=r},Ge=(e,t,r)=>{if(e[t]===void 0||r<e[t])e[t]=r},Ea=(e,t)=>{We(e,"minimum",t),Ge(e,"maximum",t)},ha=(e,t)=>{if(e.multipleOf??(e.multipleOf=[]),!e.multipleOf.includes(t))e.multipleOf.push(t)},Ta=(e,t)=>{e.patterns??(e.patterns=new Set),e.patterns.add(t)},ga=(e,t)=>{e.mime=e.mime?e.mime.filter((r)=>t.includes(r)):[...t]},Sa=(e,t)=>{if(e.format=t,t.includes("int"))e.isInt=!0},pa=(e,t)=>We(e,"minimum",t.minimum),ma=(e,t)=>Ge(e,"maximum",t.maximum),fa=(e)=>(t,r)=>{Sa(t,r.format);let[n,s]=e[r.format];We(t,"minimum",n),Ge(t,"maximum",s)},s_={greater_than:(e,t)=>We(e,t.inclusive?"minimum":"exclusiveMinimum",t.value),less_than:(e,t)=>Ge(e,t.inclusive?"maximum":"exclusiveMaximum",t.value),multiple_of:(e,t)=>ha(e,t.value),number_format:fa(un),bigint_format:fa(dn),min_length:pa,max_length:ma,length_equals:(e,t)=>Ea(e,t.length),min_size:pa,max_size:ma,size_equals:(e,t)=>Ea(e,t.size),string_format:(e,t)=>{if(Sa(e,t.format),t.pattern)Ta(e,t.pattern);if(t.format==="base64"||t.format==="base64url")e.contentEncoding=t.format;if(t.local||t.precision===-1)e.laxFormat=!0},mime_type:(e,t)=>ga(e,t.mime)};function Aa(e){let t={},r=e._zod.def,n=e._zod.traits.has("$ZodCheck")?[e,...r.checks??[]]:r.checks??[];for(let o of n)s_[o._zod.def.check]?.(t,o._zod.def);let s=e._zod.bag;if(s.minimum!==void 0)We(t,"minimum",s.minimum);if(s.exclusiveMinimum!==void 0)We(t,"exclusiveMinimum",s.exclusiveMinimum);if(s.maximum!==void 0)Ge(t,"maximum",s.maximum);if(s.exclusiveMaximum!==void 0)Ge(t,"exclusiveMaximum",s.exclusiveMaximum);if(s.multipleOf!==void 0)ha(t,s.multipleOf);if(s.format!==void 0){if(t.format??(t.format=s.format),s.format.includes("int"))t.isInt=!0}if(s.mime)ga(t,s.mime);for(let o of s.patterns??[])Ta(t,o);return t}var Ra=(e,t,r,n)=>{let s=e._zod.def,o=Tt(s.entries);if(o.length===0){r.not={};return}if(o.every((i)=>typeof i==="number"))r.type="number";if(o.every((i)=>typeof i==="string"))r.type="string";r.enum=o};var Na=(e,t,r,n)=>{bt(e,t,r,n,"Custom types cannot be represented in JSON Schema")};var Oa=(e,t,r,n)=>{bt(e,t,r,n,"Transforms cannot be represented in JSON Schema")};var ba=(e,t,r,n)=>{let s=r,o=e._zod.def,{minimum:i,maximum:c}=Aa(e);if(typeof i==="number")s.minItems=i;if(typeof c==="number")s.maxItems=c;s.type="array",s.items=H(o.element,t,{...n,path:[...n.path,"items"]})};var Ia=(e,t,r,n)=>{let s=e._zod.def,o=s.inclusive===!1,i=s.options.map((c,a)=>H(c,t,{...n,path:[...n.path,o?"oneOf":"anyOf",a]}));if(o)r.oneOf=i;else r.anyOf=i},La=(e,t,r,n)=>{let s=e._zod.def,o=H(s.left,t,{...n,path:[...n.path,"allOf",0]}),i=H(s.right,t,{...n,path:[...n.path,"allOf",1]}),c=(d)=>("allOf"in d)&&Object.keys(d).length===1,a=[...c(o)?o.allOf:[o],...c(i)?i.allOf:[i]];r.allOf=a,t.intersections.push(a)};var Ca=(e,t,r,n)=>{let s=e._zod.def,o=H(s.innerType,t,n),i=t.seen.get(e);if(t.target==="openapi-3.0")i.ref=s.innerType,r.nullable=!0;else r.anyOf=[o,{type:"null"}]},ya=(e,t,r,n)=>{let s=e._zod.def;H(s.innerType,t,n);let o=t.seen.get(e);o.ref=s.innerType},Mn=Symbol();function Da(e,t,r,n,s){let o=!1,i=JSON.stringify(e,(c,a)=>{if(typeof a!=="bigint")return a;return o=!0,null});if(!o)return JSON.parse(i);return bt(t,r,n,s,"BigInt defaults cannot be represented in JSON Schema"),Mn}var va=(e,t,r,n)=>{let s=e._zod.def;H(s.innerType,t,n);let o=t.seen.get(e);o.ref=s.innerType;let i=Da(s.defaultValue,e,t,r,n);if(i!==Mn)r.default=i},Ma=(e,t,r,n)=>{let s=e._zod.def;H(s.innerType,t,n);let o=t.seen.get(e);if(o.ref=s.innerType,t.io!=="input")return;let i=Da(s.defaultValue,e,t,r,n);if(i!==Mn)r._prefault=i},Ua=(e,t,r,n)=>{let s=e._zod.def;H(s.innerType,t,n);let o=t.seen.get(e);o.ref=s.innerType;let i;try{i=s.catchValue(void 0)}catch{bt(e,t,r,n,"Dynamic catch values are not supported in JSON Schema");return}r.default=i},wa=(e,t,r,n)=>{let s=e._zod.def,o=s.in._zod.traits.has("$ZodTransform"),i=t.io==="input"?o?s.out:s.in:s.out;H(i,t,n);let c=t.seen.get(e);c.ref=i},xa=(e,t,r,n)=>{let s=e._zod.def;H(s.innerType,t,n);let o=t.seen.get(e);o.ref=s.innerType,r.readOnly=!0};var Un=(e,t,r,n)=>{let s=e._zod.def;H(s.innerType,t,n);let o=t.seen.get(e);o.ref=s.innerType};var ka=new WeakSet([Object.prototype,Error.prototype]);function ur(e,t,r){Object.defineProperty(e,t,{configurable:!0,enumerable:!1,get(){let n=r(this);return Object.defineProperty(this,t,{value:n,configurable:!0,writable:!0}),n},set(n){Object.defineProperty(this,t,{value:n,configurable:!0,writable:!0})}})}var y_=(e,t)=>{ui.init(e,t),e.name="ZodError";let r=Object.getPrototypeOf(e);if(ka.has(r))return;ka.add(r),ur(r,"format",(n)=>(s)=>li(n,s)),ur(r,"flatten",(n)=>(s)=>di(n,s)),ur(r,"addIssue",(n)=>(s)=>{n.issues.push(s),n.message=JSON.stringify(n.issues,gt,2)}),ur(r,"addIssues",(n)=>(s)=>{n.issues.push(...s),n.message=JSON.stringify(n.issues,gt,2)}),Object.defineProperty(r,"isEmpty",{configurable:!0,enumerable:!1,get(){return this.issues.length===0}})};var X=N("ZodError",y_,void 0,{Parent:Error});var Pa=Qt(X),$a=er(X),Fa=tr(X),Ba=rr(X),Ha=Ei(X),ja=pi(X),Wa=mi(X),Ga=fi(X),za=hi(X),Xa=Ti(X),Ka=gi(X),Va=Si(X);function v_(){if(!Ae.localeError)te(On())}function Ja(){if(!Ae.memoizer)te({memoizer:ta()})}var W=N("ZodType",(e,t)=>(v_(),B.init(e,t),e.def=t,e.type=t.type,e),{check(...e){let t=this.def;return this.clone(wl(t,{checks:[...t.checks??[],...e.map((r)=>typeof r==="function"?{_zod:{check:r,def:{check:"custom"},onattach:[]}}:r)]}),{parent:!0})},with(...e){return this.check(...e)},clone(e,t){return an(this,e,t)},brand(){return this},register(e,t){return e.add(this,t),this},refine(e,t){return this.check(nE(e,t))},superRefine(e,t){return this.check(sE(e,t))},overwrite(e){return this.check(Ln(e))},optional(){return Za(this)},exactOptional(){return W_(this)},nullable(){return qa(this)},nullish(){return Za(qa(this))},nonoptional(e){return q_(this,e)},array(){return U_(this)},or(e){return x_([this,e])},and(e){return P_(this,e)},transform(e){return Ya(this,B_(e))},default(e){return X_(this,e)},prefault(e){return V_(this,e)},catch(e){return J_(this,e)},pipe(e){return Ya(this,e)},readonly(){return tE(this)},describe(e){let t=this.clone();return Ce.add(t,{description:e}),t},meta(...e){if(e.length===0)return Ce.get(this);let t=this.clone();return Ce.add(t,e[0]),t},isOptional(){return this.safeParse(void 0).success},isNullable(){return this.safeParse(null).success},apply(e,...t){return t.length===0?e(this):e(this,...t)},get "~standard"(){return Yt(this,"~standard",{...Sn(this),jsonSchema:{input:Ot(this,"input"),output:Ot(this,"output")}})},set "~standard"(e){Ie(this,"~standard",e)},parse:function e(t,r){return Pa(this,t,r,{callee:e})},parseAsync:async function e(t,r){return await $a(this,t,r,{callee:e})},safeParse(e,t){return Fa(this,e,t)},async safeParseAsync(e,t){return Ba(this,e,t)},get spa(){return this?.safeParseAsync},set spa(e){Ie(this,"spa",e)},validate(e,t){return fn(this,e,t)},validateAsync(e,t){return hn(this,e,t)},encode:function e(t,r){return Ha(this,t,r,{callee:e})},decode:function e(t,r){return ja(this,t,r,{callee:e})},encodeAsync:async function e(t,r){return await Wa(this,t,r,{callee:e})},decodeAsync:async function e(t,r){return await Ga(this,t,r,{callee:e})},safeEncode(e,t){return za(this,e,t)},safeDecode(e,t){return Xa(this,e,t)},async safeEncodeAsync(e,t){return Ka(this,e,t)},async safeDecodeAsync(e,t){return Va(this,e,t)},toJSONSchema(e){return _a(this,{})(e)},get description(){return Ce.get(this)?.description},get _def(){return this._zod.def}});var M_=N("ZodArray",(e,t)=>{Ja(),Pi.init(e,t),W.init(e,t),e._zod.processJSONSchema=(r,n,s)=>ba(e,r,n,s),e.element=t.element},{min(e,t){return this.check(cr(e,t))},nonempty(e){return this.check(cr(1,e))},max(e,t){return this.check(bn(e,t))},length(e,t){return this.check(In(e,t))},unwrap(){return this.element}});function U_(e,t){return sa(M_,e,t)}var w_=N("ZodUnion",(e,t)=>{$i.init(e,t),W.init(e,t),e._zod.processJSONSchema=(r,n,s)=>Ia(e,r,n,s),e.options=t.options});function x_(e,t){return new w_({type:"union",options:e,...q(t)})}var k_=N("ZodIntersection",(e,t)=>{Fi.init(e,t),W.init(e,t),e._zod.processJSONSchema=(r,n,s)=>La(e,r,n,s)});function P_(e,t){return new k_({type:"intersection",left:e,right:t})}var xn=N("ZodEnum",(e,t)=>{Bi.init(e,t),W.init(e,t),e._zod.processJSONSchema=(n,s,o)=>Ra(e,n,s,o),e.enum=t.entries,e.options=[...e._zod.values];let r=new Set(Object.keys(t.entries));e.extract=(n,s)=>{let o={};for(let i of n)if(r.has(i))o[i]=t.entries[i];else throw Error(`Key ${i} not found in enum`);return new xn({...t,checks:[],...q(s),entries:o})},e.exclude=(n,s)=>{let o={...t.entries};for(let i of n)if(r.has(i))delete o[i];else throw Error(`Key ${i} not found in enum`);return new xn({...t,checks:[],...q(s),entries:o})}});function $_(e,t){let r=Array.isArray(e)?Object.fromEntries(e.map((n)=>[n,n])):e;return new xn({type:"enum",entries:r,...q(t)})}var F_=N("ZodTransform",(e,t)=>{Ja(),Hi.init(e,t),W.init(e,t),e._zod.processJSONSchema=(r,n,s)=>Oa(e,r,n,s),e._zod.parse=(r,n)=>{if(n.direction==="backward")throw new St(e.constructor.name);r.addIssue=(o)=>{if(typeof o==="string")r.issues.push(Le(o,r.value,t));else{let i=o;if(i.fatal)i.continue=!1;if(i.code??(i.code="custom"),!("input"in i))i.input=r.value;i.inst??(i.inst=e),r.issues.push(Le(i))}};let s=t.transform(r.value,r);if(s instanceof Promise)return s.then((o)=>(r.value=o,r));return r.value=s,r}});function B_(e){return new F_({type:"transform",transform:e})}var H_=N("ZodOptional",(e,t)=>{An.init(e,t),W.init(e,t),e._zod.processJSONSchema=(r,n,s)=>Un(e,r,n,s),e.unwrap=()=>e._zod.def.innerType});function Za(e){return new H_({type:"optional",innerType:e})}var j_=N("ZodExactOptional",(e,t)=>{ji.init(e,t),W.init(e,t),e._zod.processJSONSchema=(r,n,s)=>Un(e,r,n,s),e.unwrap=()=>e._zod.def.innerType});function W_(e){return new j_({type:"optional",innerType:e})}var G_=N("ZodNullable",(e,t)=>{Wi.init(e,t),W.init(e,t),e._zod.processJSONSchema=(r,n,s)=>Ca(e,r,n,s),e.unwrap=()=>e._zod.def.innerType});function qa(e){return new G_({type:"nullable",innerType:e})}var z_=N("ZodDefault",(e,t)=>{Gi.init(e,t),W.init(e,t),e._zod.processJSONSchema=(r,n,s)=>va(e,r,n,s),e.unwrap=()=>e._zod.def.innerType,e.removeDefault=e.unwrap});function X_(e,t){return new z_({type:"default",innerType:e,get defaultValue(){return typeof t==="function"?t():sn(t)}})}var K_=N("ZodPrefault",(e,t)=>{zi.init(e,t),W.init(e,t),e._zod.processJSONSchema=(r,n,s)=>Ma(e,r,n,s),e.unwrap=()=>e._zod.def.innerType});function V_(e,t){return new K_({type:"prefault",innerType:e,get defaultValue(){return typeof t==="function"?t():sn(t)}})}var Z_=N("ZodNonOptional",(e,t)=>{Xi.init(e,t),W.init(e,t),e._zod.processJSONSchema=(r,n,s)=>ya(e,r,n,s),e.unwrap=()=>e._zod.def.innerType});function q_(e,t){return new Z_({type:"nonoptional",innerType:e,...q(t)})}var Y_=N("ZodCatch",(e,t)=>{Ki.init(e,t),W.init(e,t),e._zod.processJSONSchema=(r,n,s)=>Ua(e,r,n,s),e.unwrap=()=>e._zod.def.innerType,e.removeCatch=e.unwrap});function J_(e,t){return new Y_({type:"catch",innerType:e,catchValue:typeof t==="function"?t:si(t)})}var Q_=N("ZodPipe",(e,t)=>{Vi.init(e,t),W.init(e,t),e._zod.processJSONSchema=(r,n,s)=>wa(e,r,n,s),e.in=t.in,e.out=t.out});function Ya(e,t){return new Q_({type:"pipe",in:e,out:t})}var eE=N("ZodReadonly",(e,t)=>{Zi.init(e,t),W.init(e,t),e._zod.processJSONSchema=(r,n,s)=>xa(e,r,n,s),e.unwrap=()=>e._zod.def.innerType});function tE(e){return new eE({type:"readonly",innerType:e})}var rE=N("ZodCustom",(e,t)=>{qi.init(e,t),W.init(e,t),e._zod.processJSONSchema=(r,n,s)=>Na(e,r,n,s)});function nE(e,t={}){return oa(rE,e,t)}function sE(e,t){return ia(e,t)}var Qa=["user","assistant"],tN=$_(Qa);function ec(e){e.run(`
    CREATE TABLE IF NOT EXISTS transcript_segments (
      session_db_id INTEGER NOT NULL,
      prompt_number INTEGER NOT NULL,
      role TEXT NOT NULL CHECK (role IN (${Qa.map((t)=>`'${t}'`).join(", ")})),
      chunk_index INTEGER NOT NULL,
      text TEXT NOT NULL,
      created_at_epoch INTEGER NOT NULL,
      PRIMARY KEY (session_db_id, prompt_number, role, chunk_index)
    ) WITHOUT ROWID
  `),e.run(`
    CREATE TRIGGER IF NOT EXISTS forget_transcript_segments AFTER DELETE ON sdk_sessions
    BEGIN
      DELETE FROM transcript_segments WHERE session_db_id = OLD.id;
    END
  `),e.run(`
    CREATE TRIGGER IF NOT EXISTS forget_transcript_prompt AFTER DELETE ON user_prompts
    BEGIN
      DELETE FROM transcript_segments
      WHERE session_db_id = OLD.session_db_id AND prompt_number = OLD.prompt_number;
    END
  `),e.run(`
    CREATE TRIGGER IF NOT EXISTS forget_transcript_summary AFTER DELETE ON session_summaries
    WHEN OLD.prompt_number IS NOT NULL
    BEGIN
      DELETE FROM transcript_segments
      WHERE role = 'assistant'
        AND prompt_number = OLD.prompt_number
        AND session_db_id IN (SELECT id FROM sdk_sessions WHERE memory_session_id = OLD.memory_session_id);
    END
  `)}var iE=300000,nc=`
  CREATE TABLE IF NOT EXISTS sync_entity_heads (
    entity_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('observation', 'summary', 'prompt', 'work_state')),
    origin_device_id TEXT NOT NULL,
    origin_local_id TEXT NOT NULL,
    entity_rev TEXT NOT NULL,
    operation_sha256 TEXT NOT NULL,
    deleted INTEGER NOT NULL CHECK (deleted IN (0, 1)),
    updated_at_epoch INTEGER NOT NULL
  )`,sc=`
  CREATE TABLE IF NOT EXISTS sync_content_outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('observation', 'summary', 'prompt', 'work_state')),
    origin_local_id TEXT NOT NULL,
    entity_rev TEXT NOT NULL,
    body TEXT NOT NULL,
    operation_sha256 TEXT NOT NULL,
    deleted INTEGER NOT NULL DEFAULT 0 CHECK (deleted IN (0, 1)),
    created_at_epoch INTEGER NOT NULL,
    UNIQUE(entity_id, entity_rev)
  )`,oc=`
  CREATE TABLE IF NOT EXISTS sync_launch_exclusions (
    kind TEXT NOT NULL CHECK (kind IN ('observation', 'summary', 'prompt', 'work_state')),
    origin_local_id TEXT NOT NULL,
    through_rev TEXT NOT NULL,
    PRIMARY KEY (kind, origin_local_id)
  )`,y=(e)=>typeof e==="object"&&e!==null?JSON.stringify(e):e??null;function aE(e){let t=[],r=[],n=new Set,s=new Set;for(let o of e){for(let i of o.files_read??[]){if(!i||n.has(i))continue;n.add(i),t.push(i)}for(let i of o.files_modified??[]){if(!i||s.has(i))continue;s.add(i),r.push(i)}}return{files_read:t,files_edited:r}}var cE=200,uE=1000,kn=`char(${[9,10,11,12,13,32,160,5760,8192,8193,8194,8195,8196,8197,8198,8199,8200,8201,8202,8232,8233,8239,8287,12288,65279].join(", ")})`,dE=56,lE=57;function _E(e){return`session_summaries ss ${e?"JOIN":"LEFT JOIN"} sdk_sessions s ON s.memory_session_id = ss.memory_session_id`}function Pn(e){let t=Number(e);return Number.isSafeInteger(t)&&t>0?t:void 0}function $n(e){return typeof e.merged_into_project==="string"&&e.merged_into_project?[e.project,e.merged_into_project]:[e.project]}function ic(e,t){if(t<=0)return[];return Array.from({length:t},(r,n)=>n===0?e:0)}class Fn{db;syncOpsEnabled;onSearchDocumentSaved;statementCache=new Map;localSyncDeviceId="";constructor(e=gr,t={}){if(this.syncOpsEnabled=t.syncOpsEnabled??!0,this.onSearchDocumentSaved=t.onSearchDocumentSaved,e instanceof le)this.db=e;else{if(e!==":memory:")Ze(w);this.db=new le(e)}Bt(this.db,Fe),Xr(this.db),Mo(this.db,Fe),this.initializeSchema(),this.ensureWorkerPortColumn(),this.ensurePromptTrackingColumns(),this.removeSessionSummariesUniqueConstraint(),this.addObservationHierarchicalFields(),this.makeObservationsTextNullable(),this.createUserPromptsTable(),this.ensureDiscoveryTokensColumn(),this.createPendingMessagesTable(),this.renameSessionIdColumns(),this.addFailedAtEpochColumn(),this.addOnUpdateCascadeToForeignKeys(),this.addObservationContentHashColumn(),this.addSessionCustomTitleColumn(),this.addSessionPlatformSourceColumn(),this.addObservationModelColumns(),this.ensureMergedIntoProjectColumns(),this.addObservationSubagentColumns(),this.addObservationsUniqueContentHashIndex(),this.addObservationsMetadataColumn(),this.dropDeadPendingMessagesColumns(),this.ensurePendingMessagesToolUseIdColumn(),this.dropWorkerPidColumn(),this.ensureSDKSessionsPlatformContentIdentity(),this.ensureUserPromptsSessionDbId(),this.ensurePendingMessagesSessionToolUniqueIndex(),this.ensureSyncedAtColumns(),this.ensureSyncOriginColumns(),this.ensureSyncOutbox(),this.ensureSyncEntityLedger(),this.ensureSyncRevisionTextAffinity(),this.initializeSyncHubLaunchBaseline(),this.normalizeConceptTags(),this.ensureSDKSessionsObservedColumns(),this.ensureToolUsesTable(),this.ensureCommittedToolUsesTable(),this.ensureDeletedSessionCutoffTriggers(),this.ensureTelegramWrapupsTable(),this.addDedupTables(),this.refreshUnicodeTitleNormKeys(),this.ensureReinforcementColumns(),this.ensureSessionCwdColumn(),this.dropWriteOnlyUserPromptsFtsAndScopeFtsUpdateTriggers(),this.ensureProjectNocaseIndexes(),this.ensureAdvisorCallsTable(),this.ensureSessionProjectKeySourceColumn(),this.requeuePromptsDeadLetteredForSize(),this.ensureWorkStateTable(),this.ensureDeliverablesTable(),this.ensureHookSpoolConsumedTable(),this.ensureProjectRecencyIndexes(),this.ensureViewerDateIndexes(),this.ensureSessionCatalogRecencyIndex(),this.ensureMergedIntoProjectCoveringIndexes(),this.ensureNativePromptIdentity(),this.ensureObservationFileIndex(),this.ensureHistoryReplayReceiptsTable(),this.ensurePrivatePromptTurnsTable(),this.ensureHistoryReplayProjects(),this.ensureBranchScopeColumns(),ko(this.db),xo(this.db,Date.now()),this.ensureSearchVectors(),this.ensureTranscriptSegments()}ensureTranscriptSegments(){this.db.transaction(()=>{ec(this.db)}).immediate()}ensureSearchVectors(){this.db.transaction(()=>{Jo(this.db)}).immediate()}ensureHistoryReplayReceiptsTable(){this.db.run(`CREATE TABLE IF NOT EXISTS history_replay_receipts (
      source_key TEXT PRIMARY KEY, source_digest TEXT NOT NULL, observation_ids TEXT NOT NULL
    )`),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(76,new Date().toISOString())}ensureHistoryReplayProjects(){if(this.db.query("SELECT 1 FROM schema_versions WHERE version = 78").get())return;this.db.transaction(()=>{this.db.run(`CREATE TABLE IF NOT EXISTS history_replay_projects (
        provider TEXT NOT NULL, conversation_id TEXT NOT NULL, project_id TEXT NOT NULL, project TEXT NOT NULL,
        PRIMARY KEY (provider, conversation_id, project_id)
      ) WITHOUT ROWID`);let e=this.db.query(`SELECT json_extract(o.metadata, '$.importSource.provider') AS provider,
               json_extract(o.metadata, '$.importSource.conversationId') AS conversation_id,
               json_extract(o.metadata, '$.importSource.projectId') AS project_id,
               o.project, o.memory_session_id
        FROM history_replay_receipts r
        JOIN json_each(r.observation_ids) ids
        JOIN observations o ON o.id = ids.value
        WHERE CASE WHEN json_valid(o.metadata) THEN json_extract(o.metadata, '$.sourceFingerprint') END = 'history:' || r.source_key
          AND json_extract(o.metadata, '$.importSource.provider') IN ('claude', 'chatgpt')
          AND json_extract(o.metadata, '$.importSource.projectId') IS NOT NULL`).all(),t=new Map;for(let n of e){let s=[n.provider,n.conversation_id,n.project_id],o=JSON.stringify(s),i=t.get(o)??{key:s,names:new Set};t.set(o,i);let c=n.memory_session_id!==null&&ns(rs(n.provider,n.conversation_id,n.project_id,n.project),n.memory_session_id);i.names.add(c?n.project:null)}let r=this.db.prepare("INSERT OR IGNORE INTO history_replay_projects VALUES (?, ?, ?, ?)");for(let{key:n,names:s}of t.values()){let[o]=s;if(s.size===1&&o!==null)r.run(...n,o)}this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(78,new Date().toISOString())}).immediate()}ensurePrivatePromptTurnsTable(){this.db.transaction(()=>{this.db.run(`CREATE TABLE IF NOT EXISTS private_prompt_turns (
        session_db_id INTEGER NOT NULL,
        prompt_number INTEGER NOT NULL,
        created_at_epoch INTEGER NOT NULL,
        PRIMARY KEY (session_db_id, prompt_number)
      )`),this.db.run(`CREATE TRIGGER IF NOT EXISTS forget_private_prompt_turns AFTER DELETE ON sdk_sessions
        BEGIN
          DELETE FROM private_prompt_turns WHERE session_db_id = OLD.id;
        END`),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(77,new Date().toISOString())}).immediate()}ensureObservationFileIndex(){this.db.transaction(()=>{if(this.db.query("SELECT version FROM schema_versions WHERE version = 68").get())return;this.db.run(`CREATE TABLE IF NOT EXISTS observation_files (
        path TEXT NOT NULL,
        observation_id INTEGER NOT NULL REFERENCES observations(id) ON DELETE CASCADE,
        PRIMARY KEY (path, observation_id)
      )`),this.db.run("CREATE INDEX IF NOT EXISTS idx_observation_files_observation ON observation_files(observation_id)");let e=(t)=>`SELECT o.id, je.value FROM observations o, json_each(o.${t}) je
         WHERE json_valid(o.${t}) AND json_type(o.${t}) = 'array' AND je.type = 'text'`;this.db.run(`INSERT OR IGNORE INTO observation_files(observation_id, path)
        ${e("files_read")} UNION ${e("files_modified")}`),this.db.prepare("INSERT INTO schema_versions (version, applied_at) VALUES (?, ?)").run(68,new Date().toISOString())}).immediate()}indexObservationFiles(e,t,r){let n=new Set;for(let o of[...t,...r])if(typeof o==="string"&&o.length>0)n.add(o);if(n.size===0)return;let s=this.cachedStatement("INSERT OR IGNORE INTO observation_files(path, observation_id) VALUES (?, ?)");for(let o of n)s.run(o,e)}ensureNativePromptIdentity(){this.db.transaction(()=>{let e=this.db.query("PRAGMA table_info(user_prompts)").all();for(let t of["native_prompt_id","native_prompt_hash","workspace_sync_account","submitted_by_agent_id"])if(!e.some((r)=>r.name===t))this.db.run(`ALTER TABLE user_prompts ADD COLUMN ${t} TEXT`);this.db.run(`CREATE TABLE IF NOT EXISTS workspace_prompt_sources (
        platform_source TEXT NOT NULL, content_session_id TEXT NOT NULL, transcript_id TEXT NOT NULL,
        prompt_row_id INTEGER REFERENCES user_prompts(id) ON DELETE SET NULL,
        PRIMARY KEY(platform_source, content_session_id, transcript_id))`),this.db.run("CREATE INDEX IF NOT EXISTS idx_workspace_prompt_rows ON workspace_prompt_sources(prompt_row_id)"),this.db.run(`CREATE TRIGGER IF NOT EXISTS remember_deleted_transcript_prompt BEFORE DELETE ON user_prompts
        WHEN OLD.origin_device_id IS NULL AND OLD.native_prompt_id GLOB 'transcript:*'
        BEGIN
          INSERT OR IGNORE INTO workspace_prompt_sources(platform_source, content_session_id, transcript_id, prompt_row_id)
          SELECT COALESCE(NULLIF(s.platform_source,''), '${R}'), s.content_session_id,
            OLD.native_prompt_id, NULL FROM sdk_sessions s WHERE s.id = OLD.session_db_id;
        END`),this.db.run(`CREATE UNIQUE INDEX IF NOT EXISTS idx_user_prompts_native_identity
        ON user_prompts(session_db_id, native_prompt_id) WHERE native_prompt_id IS NOT NULL`),this.db.run(`CREATE INDEX IF NOT EXISTS idx_user_prompts_legacy_window
        ON user_prompts(session_db_id, created_at_epoch) WHERE native_prompt_id IS NULL`)}).immediate()}refreshUnicodeTitleNormKeys(){this.db.transaction(()=>{if(this.db.query("SELECT version FROM schema_versions WHERE version = 65").get())return;let e=this.db.prepare(`SELECT o.id, o.project, o.title, o.agent_id, o.agent_type,
        s.platform_source FROM observations o LEFT JOIN sdk_sessions s
        ON s.memory_session_id = o.memory_session_id ORDER BY o.id`),t=this.db.prepare("UPDATE observations SET title_norm_key = ? WHERE id = ?");try{for(let r of ue(e)){let n=r;t.run(Et(n.project,n.platform_source,n.title,ke(n.agent_id,n.agent_type)),n.id)}this.db.prepare("INSERT INTO schema_versions (version, applied_at) VALUES (?, ?)").run(65,new Date().toISOString())}finally{e.finalize(),t.finalize()}}).immediate()}getIndexColumns(e){return this.db.query(`PRAGMA index_info(${JSON.stringify(e)})`).all().map((t)=>t.name)}hasUniqueIndexOnColumns(e,t){return this.db.query(`PRAGMA index_list(${e})`).all().some((n)=>{if(n.unique!==1)return!1;let s=this.getIndexColumns(n.name);return s.length===t.length&&s.every((o,i)=>o===t[i])})}resolvePromptSessionDbId(e,t,r){if(t!==void 0)return t;let n=r?I(r):void 0;if(n)return this.db.prepare(`
        SELECT id
        FROM sdk_sessions
        WHERE COALESCE(NULLIF(platform_source, ''), ?) = ?
          AND content_session_id = ?
        LIMIT 1
      `).get(R,n,e)?.id??null;return this.db.prepare(`
      SELECT id
      FROM sdk_sessions
      WHERE content_session_id = ?
      ORDER BY CASE COALESCE(NULLIF(platform_source, ''), '${R}')
        WHEN '${R}' THEN 0
        ELSE 1
      END, id
      LIMIT 1
    `).get(e)?.id??null}addDedupTables(){let e=this.db.query("PRAGMA table_info(observations)").all();if(!e.some((t)=>t.name==="occurrence_count"))this.db.run("ALTER TABLE observations ADD COLUMN occurrence_count INTEGER NOT NULL DEFAULT 1");if(!e.some((t)=>t.name==="title_norm_key"))this.db.run("ALTER TABLE observations ADD COLUMN title_norm_key TEXT");this.db.run("CREATE INDEX IF NOT EXISTS idx_observations_title_norm ON observations(project, title_norm_key)"),this.db.run(`
      CREATE TABLE IF NOT EXISTS token_df (
        project TEXT    NOT NULL,
        token   TEXT    NOT NULL,
        df      INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (project, token)
      )
    `),this.db.run(`
      CREATE TABLE IF NOT EXISTS dedup_meta (
        project                TEXT    PRIMARY KEY,
        doc_count              INTEGER NOT NULL DEFAULT 0,
        last_rebuild_doc_count INTEGER NOT NULL DEFAULT 0,
        deleted_since_rebuild  INTEGER NOT NULL DEFAULT 0
      )
    `),this.db.run(`
      CREATE TABLE IF NOT EXISTS observation_dedup_candidates (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        observation_id   INTEGER NOT NULL,
        duplicate_of_id  INTEGER NOT NULL,
        project          TEXT    NOT NULL,
        method           TEXT    NOT NULL CHECK(method IN ('exact', 'idf_cosine')),
        score            REAL    NOT NULL,
        status           TEXT    NOT NULL DEFAULT 'pending'
                                 CHECK(status IN ('pending', 'merged', 'distinct', 'dismissed')),
        created_at       TEXT    NOT NULL,
        created_at_epoch INTEGER NOT NULL,
        metadata         TEXT,
        FOREIGN KEY (observation_id)  REFERENCES observations(id) ON DELETE CASCADE,
        FOREIGN KEY (duplicate_of_id) REFERENCES observations(id) ON DELETE CASCADE,
        UNIQUE(observation_id, duplicate_of_id)
      )
    `),this.db.run("CREATE INDEX IF NOT EXISTS idx_token_df_project ON token_df(project)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_dedup_candidates_project ON observation_dedup_candidates(project, status)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_dedup_candidates_obs ON observation_dedup_candidates(observation_id)"),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(dE,new Date().toISOString())}dropWorkerPidColumn(){let e=this.db.prepare("SELECT version FROM schema_versions WHERE version = ?").get(32),r=this.db.query("PRAGMA table_info(pending_messages)").all().some((n)=>n.name==="worker_pid");if(e&&!r)return;if(r)try{this.db.run("DROP INDEX IF EXISTS idx_pending_messages_worker_pid"),this.db.run("ALTER TABLE pending_messages DROP COLUMN worker_pid"),m.debug("DB","Dropped worker_pid column and its index from pending_messages")}catch(n){m.warn("DB","Failed to drop worker_pid column from pending_messages",{},n instanceof Error?n:Error(String(n)));return}if(!e)this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(32,new Date().toISOString())}ensureSDKSessionsPlatformContentIdentity(){let e=this.db.prepare("SELECT version FROM schema_versions WHERE version = ?").get(33),t=this.hasUniqueIndexOnColumns("sdk_sessions",["content_session_id"]),r=this.hasUniqueIndexOnColumns("sdk_sessions",["platform_source","content_session_id"]),s=this.db.query("PRAGMA table_info(sdk_sessions)").all().some((o)=>o.name==="platform_source");if(e&&!t&&r&&s)return;if(!s)this.db.run(`ALTER TABLE sdk_sessions ADD COLUMN platform_source TEXT NOT NULL DEFAULT '${R}'`);if(this.db.run(`
      UPDATE sdk_sessions
      SET platform_source = '${R}'
      WHERE platform_source IS NULL OR platform_source = ''
    `),t){this.db.run("PRAGMA foreign_keys = OFF"),this.db.run("BEGIN TRANSACTION");try{this.rebuildSdkSessionsWithCompositeIdentity(e),this.db.run("COMMIT")}catch(o){this.db.run("ROLLBACK");let i=o instanceof Error?o:Error(String(o));throw m.error("DB","Failed to rebuild sdk_sessions with composite identity, rolled back",{},i),o}finally{this.db.run("PRAGMA foreign_keys = ON")}return}if(this.db.run("CREATE UNIQUE INDEX IF NOT EXISTS ux_sdk_sessions_platform_content ON sdk_sessions(platform_source, content_session_id)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_sdk_sessions_platform_source ON sdk_sessions(platform_source)"),!e)this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(33,new Date().toISOString())}rebuildSdkSessionsWithCompositeIdentity(e){if(this.db.run("DROP TABLE IF EXISTS sdk_sessions_new"),this.db.run(`
      CREATE TABLE sdk_sessions_new (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        content_session_id TEXT NOT NULL,
        memory_session_id TEXT UNIQUE,
        project TEXT NOT NULL,
        platform_source TEXT NOT NULL DEFAULT '${R}',
        user_prompt TEXT,
        started_at TEXT NOT NULL,
        started_at_epoch INTEGER NOT NULL,
        completed_at TEXT,
        completed_at_epoch INTEGER,
        status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'completed', 'failed')),
        worker_port INTEGER,
        prompt_counter INTEGER DEFAULT 0,
        custom_title TEXT
      )
    `),this.db.run(`
      INSERT INTO sdk_sessions_new (
        id, content_session_id, memory_session_id, project, platform_source,
        user_prompt, started_at, started_at_epoch, completed_at, completed_at_epoch,
        status, worker_port, prompt_counter, custom_title
      )
      SELECT
        id, content_session_id, memory_session_id, project,
        COALESCE(NULLIF(platform_source, ''), '${R}'),
        user_prompt, started_at, started_at_epoch, completed_at, completed_at_epoch,
        status, worker_port, prompt_counter, custom_title
      FROM sdk_sessions
    `),this.db.run("DROP TABLE sdk_sessions"),this.db.run("ALTER TABLE sdk_sessions_new RENAME TO sdk_sessions"),this.db.run("CREATE INDEX IF NOT EXISTS idx_sdk_sessions_claude_id ON sdk_sessions(content_session_id)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_sdk_sessions_sdk_id ON sdk_sessions(memory_session_id)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_sdk_sessions_project ON sdk_sessions(project)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_sdk_sessions_status ON sdk_sessions(status)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_sdk_sessions_started ON sdk_sessions(started_at_epoch DESC)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_sdk_sessions_platform_source ON sdk_sessions(platform_source)"),this.db.run("CREATE UNIQUE INDEX IF NOT EXISTS ux_sdk_sessions_platform_content ON sdk_sessions(platform_source, content_session_id)"),!e)this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(33,new Date().toISOString())}ensureUserPromptsSessionDbId(){let e=this.db.prepare("SELECT version FROM schema_versions WHERE version = ?").get(34);if(this.db.query("SELECT name FROM sqlite_master WHERE type='table' AND name='user_prompts'").all().length===0){this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(34,new Date().toISOString());return}let n=this.db.query("PRAGMA table_info(user_prompts)").all().some((c)=>c.name==="session_db_id"),o=this.db.query("PRAGMA foreign_key_list(user_prompts)").all().some((c)=>c.table==="sdk_sessions"&&c.from==="content_session_id");if(e&&n&&!o)return;let i=n?`COALESCE(up.session_db_id, (
          SELECT s.id FROM sdk_sessions s
          WHERE s.content_session_id = up.content_session_id
          ORDER BY CASE COALESCE(NULLIF(s.platform_source, ''), '${R}')
            WHEN '${R}' THEN 0
            ELSE 1
          END, s.id
          LIMIT 1
        ))`:`(
          SELECT s.id FROM sdk_sessions s
          WHERE s.content_session_id = up.content_session_id
          ORDER BY CASE COALESCE(NULLIF(s.platform_source, ''), '${R}')
            WHEN '${R}' THEN 0
            ELSE 1
          END, s.id
          LIMIT 1
        )`;this.db.run("PRAGMA foreign_keys = OFF"),this.db.run("BEGIN TRANSACTION");try{this.rebuildUserPromptsWithSessionDbId(e,i),this.db.run("COMMIT")}catch(c){this.db.run("ROLLBACK");let a=c instanceof Error?c:Error(String(c));throw m.error("DB","Failed to rebuild user_prompts with session_db_id, rolled back",{},a),c}finally{this.db.run("PRAGMA foreign_keys = ON")}}rebuildUserPromptsWithSessionDbId(e,t){if(this.db.run("DROP TRIGGER IF EXISTS user_prompts_ai"),this.db.run("DROP TRIGGER IF EXISTS user_prompts_ad"),this.db.run("DROP TRIGGER IF EXISTS user_prompts_au"),this.db.run("DROP TABLE IF EXISTS user_prompts_new"),this.db.run(`
      CREATE TABLE user_prompts_new (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_db_id INTEGER,
        content_session_id TEXT NOT NULL,
        prompt_number INTEGER NOT NULL,
        prompt_text TEXT NOT NULL,
        created_at TEXT NOT NULL,
        created_at_epoch INTEGER NOT NULL,
        FOREIGN KEY(session_db_id) REFERENCES sdk_sessions(id) ON DELETE CASCADE
      )
    `),this.db.run(`
      INSERT INTO user_prompts_new (
        id, session_db_id, content_session_id, prompt_number,
        prompt_text, created_at, created_at_epoch
      )
      SELECT
        up.id,
        ${t},
        up.content_session_id,
        up.prompt_number,
        up.prompt_text,
        up.created_at,
        up.created_at_epoch
      FROM user_prompts up
    `),this.db.run("DROP TABLE user_prompts"),this.db.run("ALTER TABLE user_prompts_new RENAME TO user_prompts"),this.db.run("CREATE INDEX IF NOT EXISTS idx_user_prompts_session ON user_prompts(session_db_id)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_user_prompts_claude_session ON user_prompts(content_session_id)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_user_prompts_created ON user_prompts(created_at_epoch DESC)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_user_prompts_prompt_number ON user_prompts(prompt_number)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_user_prompts_lookup ON user_prompts(session_db_id, prompt_number)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_user_prompts_content_lookup ON user_prompts(content_session_id, prompt_number)"),!e)this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(34,new Date().toISOString())}ensurePendingMessagesSessionToolUniqueIndex(){let e=this.db.prepare("SELECT version FROM schema_versions WHERE version = ?").get(35);if(this.db.query("SELECT name FROM sqlite_master WHERE type='table' AND name='pending_messages'").all().length===0){this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(35,new Date().toISOString());return}let r=this.hasUniqueIndexOnColumns("pending_messages",["session_db_id","tool_use_id"]);if(e&&r)return;this.db.run("BEGIN TRANSACTION");try{this.recreatePendingSessionToolUniqueIndex(e),this.db.run("COMMIT")}catch(n){this.db.run("ROLLBACK");let s=n instanceof Error?n:Error(String(n));throw m.error("DB","Failed to recreate ux_pending_session_tool index, rolled back",{},s),n}}recreatePendingSessionToolUniqueIndex(e){if(this.db.run("DROP INDEX IF EXISTS ux_pending_session_tool"),this.db.run(`
      DELETE FROM pending_messages
       WHERE id IN (
         SELECT id
           FROM (
             SELECT id,
                    ROW_NUMBER() OVER (
                      PARTITION BY session_db_id, tool_use_id
                      ORDER BY CASE status
                        WHEN 'processing' THEN 0
                        WHEN 'pending' THEN 1
                        ELSE 2
                      END, id
                    ) AS duplicate_rank
               FROM pending_messages
              WHERE tool_use_id IS NOT NULL
           )
          WHERE duplicate_rank > 1
         )
    `),this.db.run(`
      CREATE UNIQUE INDEX IF NOT EXISTS ux_pending_session_tool
      ON pending_messages(session_db_id, tool_use_id)
      WHERE tool_use_id IS NOT NULL
    `),!e)this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(35,new Date().toISOString())}ensureSyncedAtColumns(){for(let e of["observations","session_summaries","user_prompts"]){if(!this.db.query(`PRAGMA table_info(${e})`).all().some((n)=>n.name==="synced_at"))this.db.run(`ALTER TABLE ${e} ADD COLUMN synced_at INTEGER`),m.debug("DB",`Added synced_at column to ${e} table`);this.db.run(`CREATE INDEX IF NOT EXISTS idx_${e}_unsynced ON ${e}(id) WHERE synced_at IS NULL`)}this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(39,new Date().toISOString())}ensureSyncOriginColumns(){for(let e of["observations","session_summaries","user_prompts"]){let t=this.db.query(`PRAGMA table_info(${e})`).all(),r=new Set(t.map((n)=>n.name));if(!r.has("origin_device_id"))this.db.run(`ALTER TABLE ${e} ADD COLUMN origin_device_id TEXT`),m.debug("DB",`Added origin_device_id column to ${e} table`);if(!r.has("origin_local_id"))this.db.run(`ALTER TABLE ${e} ADD COLUMN origin_local_id TEXT`),m.debug("DB",`Added origin_local_id column to ${e} table`);if(!r.has("sync_rev"))this.db.run(`ALTER TABLE ${e} ADD COLUMN sync_rev TEXT NOT NULL DEFAULT '1'`),m.debug("DB",`Added sync_rev column to ${e} table`);this.db.run(`
        CREATE UNIQUE INDEX IF NOT EXISTS ux_${e}_origin
        ON ${e}(origin_device_id, origin_local_id)
        WHERE origin_device_id IS NOT NULL
      `)}this.db.run(`
      CREATE TABLE IF NOT EXISTS sync_state (
        k TEXT PRIMARY KEY,
        v TEXT
      )
    `),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(41,new Date().toISOString())}ensureSyncOutbox(){this.db.run(`
      CREATE TABLE IF NOT EXISTS sync_outbox (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        op_uuid TEXT NOT NULL UNIQUE,
        rev TEXT NOT NULL DEFAULT '1',
        body TEXT NOT NULL,
        canonical_body TEXT,
        operation_sha256 TEXT,
        created_at_epoch INTEGER NOT NULL
      )
    `);let e=new Set(this.db.query("PRAGMA table_info(sync_outbox)").all().map((t)=>t.name));if(!e.has("canonical_body"))this.db.run("ALTER TABLE sync_outbox ADD COLUMN canonical_body TEXT");if(!e.has("operation_sha256"))this.db.run("ALTER TABLE sync_outbox ADD COLUMN operation_sha256 TEXT");this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(42,new Date().toISOString())}ensureSyncRevisionTextAffinity(){let e=[{table:"observations",column:"sync_rev",temporary:"sync_rev_text_v46"},{table:"session_summaries",column:"sync_rev",temporary:"sync_rev_text_v46"},{table:"user_prompts",column:"sync_rev",temporary:"sync_rev_text_v46"},{table:"sync_outbox",column:"rev",temporary:"rev_text_v46"}],t=(o,i)=>this.db.query(`PRAGMA table_info(${o})`).all().find((c)=>c.name===i),r=(o)=>o?.type.trim().toUpperCase()==="TEXT";if(this.db.prepare("SELECT version FROM schema_versions WHERE version = ?").get(46)&&e.every((o)=>r(t(o.table,o.column))))return;this.db.transaction(()=>{for(let o of e){let i=this.db.query(`PRAGMA table_info(${o.table})`).all(),c=i.find((d)=>d.name===o.column);if(!c)throw Error(`schema v46: missing ${o.table}.${o.column}`);for(let d of ue(this.db.query(`
          SELECT CAST(id AS TEXT) AS row_id,
                 typeof(${o.column}) AS storage_type,
                 CAST(${o.column} AS TEXT) AS revision
          FROM ${o.table}
        `))){let u=d;if(u.storage_type==="real")throw Error(`schema v46: ${o.table}.${o.column} row ${u.row_id} is REAL and unrecoverably rounded`);if(u.storage_type!=="integer"&&u.storage_type!=="text")throw Error(`schema v46: ${o.table}.${o.column} row ${u.row_id} has unsupported ${u.storage_type} storage`);try{lt(u.revision,{positive:!0})}catch{throw Error(`schema v46: ${o.table}.${o.column} row ${u.row_id} is not a positive canonical uint64 revision`)}}if(r(c))continue;if(i.some((d)=>d.name===o.temporary))throw Error(`schema v46: unexpected temporary column ${o.table}.${o.temporary}`);this.db.run(`ALTER TABLE ${o.table} ADD COLUMN ${o.temporary} TEXT NOT NULL DEFAULT '1'`),this.db.run(`UPDATE ${o.table} SET ${o.temporary} = CAST(${o.column} AS TEXT)`);let a=this.db.prepare(`
          SELECT CAST(id AS TEXT) AS row_id
          FROM ${o.table}
          WHERE ${o.temporary} <> CAST(${o.column} AS TEXT)
          LIMIT 1
        `).get();if(a)throw Error(`schema v46: failed to copy ${o.table}.${o.column} row ${a.row_id} exactly`);this.db.run(`ALTER TABLE ${o.table} DROP COLUMN ${o.column}`),this.db.run(`ALTER TABLE ${o.table} RENAME COLUMN ${o.temporary} TO ${o.column}`)}this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(46,new Date().toISOString())})()}ensureSyncEntityLedger(){if(Xo(this.db),this.db.run(nc),this.widenSyncKindCheck("sync_entity_heads",nc),this.db.run(sc),!new Set(this.db.query("PRAGMA table_info(sync_content_outbox)").all().map((t)=>t.name)).has("deleted"))this.db.run("ALTER TABLE sync_content_outbox ADD COLUMN deleted INTEGER NOT NULL DEFAULT 0"),this.db.run(`
        UPDATE sync_content_outbox
        SET deleted = CASE WHEN json_extract(body, '$.deleted') = 1 THEN 1 ELSE 0 END
      `);this.widenSyncKindCheck("sync_content_outbox",sc),this.db.run("CREATE INDEX IF NOT EXISTS idx_sync_content_outbox_kind_pending ON sync_content_outbox(kind, deleted DESC, id)"),this.db.run(`
      CREATE TABLE IF NOT EXISTS sync_dead_letter (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        lane TEXT NOT NULL CHECK (lane IN ('content', 'mutation')),
        queue_key TEXT NOT NULL,
        kind TEXT,
        origin_local_id TEXT,
        entity_rev TEXT,
        reason TEXT NOT NULL,
        raw_body TEXT,
        created_at_epoch INTEGER NOT NULL,
        UNIQUE(lane, queue_key, entity_rev, reason)
      )
    `),this.db.run(`
      CREATE TABLE IF NOT EXISTS sync_pull_quarantine (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        epoch TEXT NOT NULL,
        seq TEXT NOT NULL,
        kind TEXT,
        entity_id TEXT,
        origin_device_id TEXT,
        origin_local_id TEXT,
        entity_rev TEXT,
        operation_sha256 TEXT,
        reason TEXT NOT NULL,
        raw_body TEXT NOT NULL,
        retryable INTEGER NOT NULL DEFAULT 0 CHECK (retryable IN (0, 1)),
        created_at_epoch INTEGER NOT NULL,
        UNIQUE(epoch, seq)
      )
    `),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(44,new Date().toISOString()),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(45,new Date().toISOString())}widenSyncKindCheck(e,t){let r=this.db.prepare("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?").get(e);if(!r||r.sql.includes("'work_state'"))return;let n=this.db.query(`PRAGMA table_info(${e})`).all().map((o)=>o.name).join(", "),s=`${e}_pre_work_state`;this.db.transaction(()=>{this.db.run(`DROP TABLE IF EXISTS ${s}`),this.db.run(`ALTER TABLE ${e} RENAME TO ${s}`),this.db.run(t),this.db.run(`INSERT INTO ${e} (${n}) SELECT ${n} FROM ${s}`),this.db.run(`DROP TABLE ${s}`)}).immediate(),m.info("DB",`Rebuilt ${e} to admit the work_state sync kind`)}initializeSyncHubLaunchBaseline(){let e=[{table:"observations",kind:"observation"},{table:"session_summaries",kind:"summary"},{table:"user_prompts",kind:"prompt"}],t=this.db.prepare(`
      SELECT 1 AS present FROM sqlite_master
      WHERE type = 'table' AND name = 'sync_launch_exclusions'
    `).get()!=null;this.db.run(oc),this.widenSyncKindCheck("sync_launch_exclusions",oc);let r=this.db.prepare("SELECT version, applied_at FROM schema_versions WHERE version = ?").get(47);if(!r){let i=Date.now();this.db.transaction(()=>{this.db.run("DELETE FROM sync_launch_exclusions");for(let{table:d,kind:u}of e)this.db.prepare(`
            INSERT INTO sync_launch_exclusions (kind, origin_local_id, through_rev)
            SELECT ?, CAST(id AS TEXT), CAST(sync_rev AS TEXT)
            FROM ${d}
            WHERE origin_device_id IS NULL
          `).run(u),this.db.prepare(`
            UPDATE ${d} SET synced_at = ?
            WHERE synced_at IS NULL AND origin_device_id IS NULL
          `).run(i);this.db.run("DELETE FROM sync_outbox"),this.db.run("DELETE FROM sync_content_outbox"),this.db.run("DELETE FROM sync_dead_letter"),this.db.run("DELETE FROM sync_state");let a=new Date(i).toISOString();this.db.prepare("INSERT INTO schema_versions (version, applied_at) VALUES (?, ?)").run(47,a),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(48,a)})();return}if(this.db.prepare("SELECT version FROM schema_versions WHERE version = ?").get(48)&&t)return;let s=Date.parse(r.applied_at);if(!Number.isSafeInteger(s)||s<0)throw Error(`schema v48: invalid v47 applied_at ${r.applied_at}`);this.db.transaction(()=>{for(let{table:i,kind:c}of e)this.db.prepare(`
          INSERT OR IGNORE INTO sync_launch_exclusions (kind, origin_local_id, through_rev)
          SELECT ?, CAST(id AS TEXT), CAST(sync_rev AS TEXT)
          FROM ${i}
          WHERE origin_device_id IS NULL
            AND synced_at > 0
            AND synced_at <= ?
        `).run(c,s);this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(48,new Date().toISOString())})()}normalizeConceptTags(){if(this.db.prepare("SELECT version FROM schema_versions WHERE version = ?").get(49))return;let t=0;this.db.transaction(()=>{let n=this.db.prepare(`
        SELECT CAST(id AS TEXT) AS id, origin_device_id, CAST(sync_rev AS TEXT) AS sync_rev
        FROM observations
        WHERE concepts LIKE '%:%' AND json_valid(concepts)
      `).all();t=n.length,this.db.run(`
        UPDATE observations
        SET concepts = (
          SELECT json_group_array(
            CASE WHEN instr(value, ':') > 0
                 THEN trim(substr(value, 1, instr(value, ':') - 1))
                 ELSE value END)
          FROM json_each(observations.concepts))
        WHERE concepts LIKE '%:%' AND json_valid(concepts)
      `);for(let s of n){if(s.origin_device_id!==null)continue;let o=Pt(s.sync_rev);this.db.prepare(`
          UPDATE observations SET sync_rev = ?, synced_at = NULL
          WHERE id = ? AND origin_device_id IS NULL
        `).run(o,s.id)}this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(49,new Date().toISOString())})(),m.debug("DB",`Normalized prefixed concept tags in ${t} observations (v49)`)}dropDeadPendingMessagesColumns(){let e=this.db.prepare("SELECT version FROM schema_versions WHERE version = ?").get(31),t=this.db.query("PRAGMA table_info(pending_messages)").all(),r=new Set(t.map((o)=>o.name)),s=["retry_count","failed_at_epoch","completed_at_epoch"].filter((o)=>r.has(o));if(e&&s.length===0)return;if(s.length>0){this.db.run("BEGIN TRANSACTION");try{this.db.run("DELETE FROM pending_messages WHERE status NOT IN ('pending', 'processing')");for(let o of s)this.db.run(`ALTER TABLE pending_messages DROP COLUMN ${o}`),m.debug("DB",`Dropped dead column ${o} from pending_messages`);if(!e)this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(31,new Date().toISOString());this.db.run("COMMIT")}catch(o){this.db.run("ROLLBACK"),m.warn("DB","Failed to drop dead columns from pending_messages",{},o instanceof Error?o:Error(String(o)));return}return}if(!e)this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(31,new Date().toISOString())}initializeSchema(){this.db.run(`
      CREATE TABLE IF NOT EXISTS schema_versions (
        id INTEGER PRIMARY KEY,
        version INTEGER UNIQUE NOT NULL,
        applied_at TEXT NOT NULL
      )
    `),this.db.run(`
      CREATE TABLE IF NOT EXISTS sdk_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        content_session_id TEXT NOT NULL,
        memory_session_id TEXT UNIQUE,
        project TEXT NOT NULL,
        platform_source TEXT NOT NULL DEFAULT 'claude',
        user_prompt TEXT,
        started_at TEXT NOT NULL,
        started_at_epoch INTEGER NOT NULL,
        completed_at TEXT,
        completed_at_epoch INTEGER,
        status TEXT CHECK(status IN ('active', 'completed', 'failed')) NOT NULL DEFAULT 'active'
      );

      CREATE INDEX IF NOT EXISTS idx_sdk_sessions_claude_id ON sdk_sessions(content_session_id);
      CREATE INDEX IF NOT EXISTS idx_sdk_sessions_sdk_id ON sdk_sessions(memory_session_id);
      CREATE INDEX IF NOT EXISTS idx_sdk_sessions_project ON sdk_sessions(project);
      CREATE INDEX IF NOT EXISTS idx_sdk_sessions_status ON sdk_sessions(status);
      CREATE INDEX IF NOT EXISTS idx_sdk_sessions_started ON sdk_sessions(started_at_epoch DESC);

      CREATE TABLE IF NOT EXISTS observations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        memory_session_id TEXT NOT NULL,
        project TEXT NOT NULL,
        text TEXT NOT NULL,
        type TEXT NOT NULL,
        created_at TEXT NOT NULL,
        created_at_epoch INTEGER NOT NULL,
        FOREIGN KEY(memory_session_id) REFERENCES sdk_sessions(memory_session_id) ON DELETE CASCADE ON UPDATE CASCADE
      );

      CREATE INDEX IF NOT EXISTS idx_observations_sdk_session ON observations(memory_session_id);
      CREATE INDEX IF NOT EXISTS idx_observations_project ON observations(project);
      CREATE INDEX IF NOT EXISTS idx_observations_type ON observations(type);
      CREATE INDEX IF NOT EXISTS idx_observations_created ON observations(created_at_epoch DESC);

      CREATE TABLE IF NOT EXISTS session_summaries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        memory_session_id TEXT UNIQUE NOT NULL,
        project TEXT NOT NULL,
        request TEXT,
        investigated TEXT,
        learned TEXT,
        completed TEXT,
        next_steps TEXT,
        files_read TEXT,
        files_edited TEXT,
        notes TEXT,
        created_at TEXT NOT NULL,
        created_at_epoch INTEGER NOT NULL,
        FOREIGN KEY(memory_session_id) REFERENCES sdk_sessions(memory_session_id) ON DELETE CASCADE ON UPDATE CASCADE
      );

      CREATE INDEX IF NOT EXISTS idx_session_summaries_sdk_session ON session_summaries(memory_session_id);
      CREATE INDEX IF NOT EXISTS idx_session_summaries_project ON session_summaries(project);
      CREATE INDEX IF NOT EXISTS idx_session_summaries_created ON session_summaries(created_at_epoch DESC);
    `),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(4,new Date().toISOString()),this.ensureObservationsTypeCheckRemoved()}ensureObservationsTypeCheckRemoved(){if(this.db.query("SELECT 1 FROM schema_versions WHERE version = 79").get())return;let e=this.db.query("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'observations'").get(),t=/\s*CHECK\s*\(\s*type\s+IN\s*\([^)]*\)\s*\)/i;if(!e?.sql||!t.test(e.sql)){this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(79,new Date().toISOString());return}let r=e.sql.replace(/^CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?["`\[]?observations["`\]]?/i,"CREATE TABLE observations_new").replace(t,""),s=this.db.query("PRAGMA table_info(observations)").all().map((c)=>`"${c.name.replace(/"/g,'""')}"`).join(", "),o=this.db.query("SELECT sql FROM sqlite_master WHERE type IN ('index', 'trigger') AND tbl_name = 'observations' AND sql IS NOT NULL").all().map((c)=>c.sql),i=this.db.query("PRAGMA foreign_keys").get();this.db.run("PRAGMA foreign_keys = OFF");try{this.db.transaction(()=>{this.db.run(r),this.db.run(`INSERT INTO observations_new (${s}) SELECT ${s} FROM observations`),this.db.run(`
          UPDATE sqlite_sequence AS replacement SET seq = previous.seq
          FROM sqlite_sequence AS previous
          WHERE replacement.name = 'observations_new' AND previous.name = 'observations'
            AND replacement.seq < previous.seq
        `),this.db.run("DROP TABLE observations"),this.db.run("ALTER TABLE observations_new RENAME TO observations");for(let c of o)this.db.run(c);this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(79,new Date().toISOString())}).immediate()}finally{this.db.run(`PRAGMA foreign_keys = ${i.foreign_keys?"ON":"OFF"}`)}m.debug("DB","Removed legacy CHECK constraint from observations.type")}ensureWorkerPortColumn(){if(!this.db.query("PRAGMA table_info(sdk_sessions)").all().some((r)=>r.name==="worker_port"))this.db.run("ALTER TABLE sdk_sessions ADD COLUMN worker_port INTEGER"),m.debug("DB","Added worker_port column to sdk_sessions table");this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(5,new Date().toISOString())}ensurePromptTrackingColumns(){if(!this.db.query("PRAGMA table_info(sdk_sessions)").all().some((i)=>i.name==="prompt_counter"))this.db.run("ALTER TABLE sdk_sessions ADD COLUMN prompt_counter INTEGER DEFAULT 0"),m.debug("DB","Added prompt_counter column to sdk_sessions table");if(!this.db.query("PRAGMA table_info(observations)").all().some((i)=>i.name==="prompt_number"))this.db.run("ALTER TABLE observations ADD COLUMN prompt_number INTEGER"),m.debug("DB","Added prompt_number column to observations table");if(!this.db.query("PRAGMA table_info(session_summaries)").all().some((i)=>i.name==="prompt_number"))this.db.run("ALTER TABLE session_summaries ADD COLUMN prompt_number INTEGER"),m.debug("DB","Added prompt_number column to session_summaries table");this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(6,new Date().toISOString())}repairOrphanedSessionParents(e){let t=this.db.prepare(`
      SELECT COUNT(DISTINCT c.memory_session_id) AS n
      FROM ${e} c
      WHERE c.memory_session_id IS NOT NULL
        AND NOT EXISTS (SELECT 1 FROM sdk_sessions s WHERE s.memory_session_id = c.memory_session_id)
    `).get().n;if(t===0)return;this.db.run(`
      INSERT INTO sdk_sessions
        (content_session_id, memory_session_id, project, started_at, started_at_epoch, status)
      SELECT
        c.memory_session_id,
        c.memory_session_id,
        MIN(c.project),
        MIN(c.created_at),
        MIN(c.created_at_epoch),
        'completed'
      FROM ${e} c
      WHERE c.memory_session_id IS NOT NULL
        AND NOT EXISTS (SELECT 1 FROM sdk_sessions s WHERE s.memory_session_id = c.memory_session_id)
      GROUP BY c.memory_session_id
      ON CONFLICT DO NOTHING
    `),m.warn("DB",`Created ${t} stub sdk_sessions parent(s) for orphaned ${e} rows before rebuild (#3378)`)}hasMemorySessionIdOnUpdateCascade(e){return this.db.query(`PRAGMA foreign_key_list(${e})`).all().some((r)=>r.table==="sdk_sessions"&&r.from==="memory_session_id"&&r.on_update==="CASCADE")}carryLiveColumnsOntoNewTable(e,t,r){let n=this.db.query(`PRAGMA table_info(${e})`).all(),s=n.filter((o)=>!r.includes(o.name));for(let o of s){let i=o.type?` ${o.type}`:"",c=o.dflt_value===null||o.dflt_value===void 0?"":` DEFAULT ${o.dflt_value}`;this.db.run(`ALTER TABLE ${t} ADD COLUMN "${o.name}"${i}${c}`),m.debug("DB",`Carried ${o.name} over the ${e} rebuild (#3849)`)}return n.map((o)=>o.name)}removeSessionSummariesUniqueConstraint(){if(!this.db.query("PRAGMA index_list(session_summaries)").all().some((i)=>i.unique===1&&i.origin==="u")){this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(7,new Date().toISOString());return}m.debug("DB","Removing UNIQUE constraint from session_summaries.memory_session_id"),this.db.run("BEGIN TRANSACTION"),this.repairOrphanedSessionParents("session_summaries");let r=["id","memory_session_id","project","request","investigated","learned","completed","next_steps","files_read","files_edited","notes","prompt_number","created_at","created_at_epoch"],s=this.db.query("PRAGMA table_info(session_summaries)").all().filter((i)=>!r.includes(i.name));this.db.run("DROP TABLE IF EXISTS session_summaries_new"),this.db.run(`
      CREATE TABLE session_summaries_new (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        memory_session_id TEXT NOT NULL,
        project TEXT NOT NULL,
        request TEXT,
        investigated TEXT,
        learned TEXT,
        completed TEXT,
        next_steps TEXT,
        files_read TEXT,
        files_edited TEXT,
        notes TEXT,
        prompt_number INTEGER,
        created_at TEXT NOT NULL,
        created_at_epoch INTEGER NOT NULL,
        FOREIGN KEY(memory_session_id) REFERENCES sdk_sessions(memory_session_id) ON DELETE CASCADE ON UPDATE CASCADE
      )
    `);for(let i of s){let c=i.type?` ${i.type}`:"",a=i.dflt_value===null||i.dflt_value===void 0?"":` DEFAULT ${i.dflt_value}`;this.db.run(`ALTER TABLE session_summaries_new ADD COLUMN "${i.name}"${c}${a}`),m.debug("DB",`Carried ${i.name} over the session_summaries UNIQUE-constraint rebuild (#3890)`)}let o=[...r,...s.map((i)=>i.name)].map((i)=>`"${i}"`).join(", ");this.db.run(`
      INSERT INTO session_summaries_new (${o})
      SELECT ${o}
      FROM session_summaries
    `),this.db.run("DROP TABLE session_summaries"),this.db.run("ALTER TABLE session_summaries_new RENAME TO session_summaries"),this.db.run(`
      CREATE INDEX idx_session_summaries_sdk_session ON session_summaries(memory_session_id);
      CREATE INDEX idx_session_summaries_project ON session_summaries(project);
      CREATE INDEX idx_session_summaries_created ON session_summaries(created_at_epoch DESC);
    `),this.recreateFtsTriggersIfIndexed("session_summaries"),this.db.run("COMMIT"),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(7,new Date().toISOString()),m.debug("DB","Successfully removed UNIQUE constraint from session_summaries.memory_session_id")}addObservationHierarchicalFields(){if(this.db.prepare("SELECT version FROM schema_versions WHERE version = ?").get(8))return;if(this.db.query("PRAGMA table_info(observations)").all().some((n)=>n.name==="title")){this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(8,new Date().toISOString());return}m.debug("DB","Adding hierarchical fields to observations table"),this.db.run(`
      ALTER TABLE observations ADD COLUMN title TEXT;
      ALTER TABLE observations ADD COLUMN subtitle TEXT;
      ALTER TABLE observations ADD COLUMN facts TEXT;
      ALTER TABLE observations ADD COLUMN narrative TEXT;
      ALTER TABLE observations ADD COLUMN concepts TEXT;
      ALTER TABLE observations ADD COLUMN files_read TEXT;
      ALTER TABLE observations ADD COLUMN files_modified TEXT;
    `),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(8,new Date().toISOString()),m.debug("DB","Successfully added hierarchical fields to observations table")}makeObservationsTextNullable(){if(this.db.prepare("SELECT version FROM schema_versions WHERE version = ?").get(9))return;let r=this.db.query("PRAGMA table_info(observations)").all().find((n)=>n.name==="text");if(!r||r.notnull===0){this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(9,new Date().toISOString());return}m.debug("DB","Making observations.text nullable"),this.db.run("BEGIN TRANSACTION"),this.repairOrphanedSessionParents("observations"),this.db.run("DROP TABLE IF EXISTS observations_new"),this.db.run(`
      CREATE TABLE observations_new (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        memory_session_id TEXT NOT NULL,
        project TEXT NOT NULL,
        text TEXT,
        type TEXT NOT NULL,
        title TEXT,
        subtitle TEXT,
        facts TEXT,
        narrative TEXT,
        concepts TEXT,
        files_read TEXT,
        files_modified TEXT,
        prompt_number INTEGER,
        created_at TEXT NOT NULL,
        created_at_epoch INTEGER NOT NULL,
        FOREIGN KEY(memory_session_id) REFERENCES sdk_sessions(memory_session_id) ON DELETE CASCADE ON UPDATE CASCADE
      )
    `),this.db.run(`
      INSERT INTO observations_new
      SELECT id, memory_session_id, project, text, type, title, subtitle, facts,
             narrative, concepts, files_read, files_modified, prompt_number,
             created_at, created_at_epoch
      FROM observations
    `),this.db.run("DROP TABLE observations"),this.db.run("ALTER TABLE observations_new RENAME TO observations"),this.db.run(`
      CREATE INDEX idx_observations_sdk_session ON observations(memory_session_id);
      CREATE INDEX idx_observations_project ON observations(project);
      CREATE INDEX idx_observations_type ON observations(type);
      CREATE INDEX idx_observations_created ON observations(created_at_epoch DESC);
    `),this.recreateFtsTriggersIfIndexed("observations"),this.db.run("COMMIT"),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(9,new Date().toISOString()),m.debug("DB","Successfully made observations.text nullable")}recreateFtsTriggersIfIndexed(e){let t=`${e}_fts`;if(!(this.db.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name = ?").all(t).length>0))return;this.db.run(`INSERT INTO ${t}(${t}) VALUES('rebuild')`),this.db.run(e==="observations"?qr:Yr)}createUserPromptsTable(){if(this.db.prepare("SELECT version FROM schema_versions WHERE version = ?").get(10))return;if(this.db.query("PRAGMA table_info(user_prompts)").all().length>0){this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(10,new Date().toISOString());return}m.debug("DB","Creating user_prompts table"),this.db.run("BEGIN TRANSACTION"),this.db.run(`
      CREATE TABLE user_prompts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_db_id INTEGER,
        content_session_id TEXT NOT NULL,
        prompt_number INTEGER NOT NULL,
        prompt_text TEXT NOT NULL,
        created_at TEXT NOT NULL,
        created_at_epoch INTEGER NOT NULL,
        FOREIGN KEY(session_db_id) REFERENCES sdk_sessions(id) ON DELETE CASCADE
      );

      CREATE INDEX idx_user_prompts_session ON user_prompts(session_db_id);
      CREATE INDEX idx_user_prompts_claude_session ON user_prompts(content_session_id);
      CREATE INDEX idx_user_prompts_created ON user_prompts(created_at_epoch DESC);
      CREATE INDEX idx_user_prompts_prompt_number ON user_prompts(prompt_number);
      CREATE INDEX idx_user_prompts_lookup ON user_prompts(session_db_id, prompt_number);
      CREATE INDEX idx_user_prompts_content_lookup ON user_prompts(content_session_id, prompt_number);
    `),this.db.run("COMMIT"),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(10,new Date().toISOString()),m.debug("DB","Successfully created user_prompts table")}ensureDiscoveryTokensColumn(){if(!this.db.query("PRAGMA table_info(observations)").all().some((s)=>s.name==="discovery_tokens"))this.db.run("ALTER TABLE observations ADD COLUMN discovery_tokens INTEGER DEFAULT 0"),m.debug("DB","Added discovery_tokens column to observations table");if(!this.db.query("PRAGMA table_info(session_summaries)").all().some((s)=>s.name==="discovery_tokens"))this.db.run("ALTER TABLE session_summaries ADD COLUMN discovery_tokens INTEGER DEFAULT 0"),m.debug("DB","Added discovery_tokens column to session_summaries table");this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(11,new Date().toISOString())}createPendingMessagesTable(){if(this.db.prepare("SELECT version FROM schema_versions WHERE version = ?").get(16))return;if(this.db.query("SELECT name FROM sqlite_master WHERE type='table' AND name='pending_messages'").all().length>0){this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(16,new Date().toISOString());return}m.debug("DB","Creating pending_messages table"),this.db.run(`
      CREATE TABLE pending_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_db_id INTEGER NOT NULL,
        content_session_id TEXT NOT NULL,
        message_type TEXT NOT NULL CHECK(message_type IN ('observation', 'summarize')),
        tool_name TEXT,
        tool_input TEXT,
        tool_response TEXT,
        cwd TEXT,
        last_user_message TEXT,
        last_assistant_message TEXT,
        prompt_number INTEGER,
        status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'processing')),
        created_at_epoch INTEGER NOT NULL,
        FOREIGN KEY (session_db_id) REFERENCES sdk_sessions(id) ON DELETE CASCADE
      )
    `),this.db.run("CREATE INDEX IF NOT EXISTS idx_pending_messages_session ON pending_messages(session_db_id)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_pending_messages_status ON pending_messages(status)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_pending_messages_claude_session ON pending_messages(content_session_id)"),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(16,new Date().toISOString()),m.debug("DB","pending_messages table created successfully")}renameSessionIdColumns(){if(this.db.prepare("SELECT version FROM schema_versions WHERE version = ?").get(17))return;m.debug("DB","Checking session ID columns for semantic clarity rename");let t=0,r=(n,s,o)=>{let i=this.db.query(`PRAGMA table_info(${n})`).all(),c=i.some((d)=>d.name===s);if(i.some((d)=>d.name===o))return!1;if(c)return this.db.run(`ALTER TABLE ${n} RENAME COLUMN ${s} TO ${o}`),m.debug("DB",`Renamed ${n}.${s} to ${o}`),!0;return m.warn("DB",`Column ${s} not found in ${n}, skipping rename`),!1};if(r("sdk_sessions","claude_session_id","content_session_id"))t++;if(r("sdk_sessions","sdk_session_id","memory_session_id"))t++;if(r("pending_messages","claude_session_id","content_session_id"))t++;if(r("observations","sdk_session_id","memory_session_id"))t++;if(r("session_summaries","sdk_session_id","memory_session_id"))t++;if(r("user_prompts","claude_session_id","content_session_id"))t++;if(this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(17,new Date().toISOString()),t>0)m.debug("DB",`Successfully renamed ${t} session ID columns`);else m.debug("DB","No session ID column renames needed (already up to date)")}addFailedAtEpochColumn(){if(this.db.prepare("SELECT version FROM schema_versions WHERE version = ?").get(20))return;if(!this.db.query("PRAGMA table_info(pending_messages)").all().some((n)=>n.name==="failed_at_epoch"))this.db.run("ALTER TABLE pending_messages ADD COLUMN failed_at_epoch INTEGER"),m.debug("DB","Added failed_at_epoch column to pending_messages table");this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(20,new Date().toISOString())}addOnUpdateCascadeToForeignKeys(){let e=!this.hasMemorySessionIdOnUpdateCascade("observations"),t=!this.hasMemorySessionIdOnUpdateCascade("session_summaries");if(!e&&!t){this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(21,new Date().toISOString());return}m.debug("DB","Adding ON UPDATE CASCADE to FK constraints on observations and session_summaries"),this.db.run("PRAGMA foreign_keys = OFF"),this.db.run("BEGIN TRANSACTION");let r=["id","memory_session_id","project","text","type","title","subtitle","facts","narrative","concepts","files_read","files_modified","prompt_number","discovery_tokens","created_at","created_at_epoch"],n=`
      CREATE TABLE observations_new (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        memory_session_id TEXT NOT NULL,
        project TEXT NOT NULL,
        text TEXT,
        type TEXT NOT NULL,
        title TEXT,
        subtitle TEXT,
        facts TEXT,
        narrative TEXT,
        concepts TEXT,
        files_read TEXT,
        files_modified TEXT,
        prompt_number INTEGER,
        discovery_tokens INTEGER DEFAULT 0,
        created_at TEXT NOT NULL,
        created_at_epoch INTEGER NOT NULL,
        FOREIGN KEY(memory_session_id) REFERENCES sdk_sessions(memory_session_id) ON DELETE CASCADE ON UPDATE CASCADE
      )
    `,s=`
      CREATE INDEX idx_observations_sdk_session ON observations(memory_session_id);
      CREATE INDEX idx_observations_project ON observations(project);
      CREATE INDEX idx_observations_type ON observations(type);
      CREATE INDEX idx_observations_created ON observations(created_at_epoch DESC);
    `,o=["id","memory_session_id","project","request","investigated","learned","completed","next_steps","files_read","files_edited","notes","prompt_number","discovery_tokens","created_at","created_at_epoch"],i=`
      CREATE TABLE session_summaries_new (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        memory_session_id TEXT NOT NULL,
        project TEXT NOT NULL,
        request TEXT,
        investigated TEXT,
        learned TEXT,
        completed TEXT,
        next_steps TEXT,
        files_read TEXT,
        files_edited TEXT,
        notes TEXT,
        prompt_number INTEGER,
        discovery_tokens INTEGER DEFAULT 0,
        created_at TEXT NOT NULL,
        created_at_epoch INTEGER NOT NULL,
        FOREIGN KEY(memory_session_id) REFERENCES sdk_sessions(memory_session_id) ON DELETE CASCADE ON UPDATE CASCADE
      )
    `,c=`
      CREATE INDEX idx_session_summaries_sdk_session ON session_summaries(memory_session_id);
      CREATE INDEX idx_session_summaries_project ON session_summaries(project);
      CREATE INDEX idx_session_summaries_created ON session_summaries(created_at_epoch DESC);
    `;try{if(e)this.db.run("DROP TRIGGER IF EXISTS observations_ai"),this.db.run("DROP TRIGGER IF EXISTS observations_ad"),this.db.run("DROP TRIGGER IF EXISTS observations_au"),this.db.run("DROP TABLE IF EXISTS observations_new"),this.recreateObservationsWithCascade(n,r,s);if(t)this.db.run("DROP TRIGGER IF EXISTS session_summaries_ai"),this.db.run("DROP TRIGGER IF EXISTS session_summaries_ad"),this.db.run("DROP TRIGGER IF EXISTS session_summaries_au"),this.db.run("DROP TABLE IF EXISTS session_summaries_new"),this.recreateSessionSummariesWithCascade(i,o,c);this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(21,new Date().toISOString()),this.db.run("COMMIT"),this.db.run("PRAGMA foreign_keys = ON"),m.debug("DB","Successfully added ON UPDATE CASCADE to FK constraints")}catch(a){if(this.db.run("ROLLBACK"),this.db.run("PRAGMA foreign_keys = ON"),a instanceof Error)throw a;throw Error(String(a))}}recreateObservationsWithCascade(e,t,r){this.db.run(e);let s=this.carryLiveColumnsOntoNewTable("observations","observations_new",t).map((o)=>`"${o}"`).join(", ");this.db.run(`INSERT INTO observations_new (${s}) SELECT ${s} FROM observations`),this.db.run("DROP TABLE observations"),this.db.run("ALTER TABLE observations_new RENAME TO observations"),this.db.run(r),this.recreateFtsTriggersIfIndexed("observations")}recreateSessionSummariesWithCascade(e,t,r){this.db.run(e);let s=this.carryLiveColumnsOntoNewTable("session_summaries","session_summaries_new",t).map((o)=>`"${o}"`).join(", ");this.db.run(`INSERT INTO session_summaries_new (${s}) SELECT ${s} FROM session_summaries`),this.db.run("DROP TABLE session_summaries"),this.db.run("ALTER TABLE session_summaries_new RENAME TO session_summaries"),this.db.run(r),this.recreateFtsTriggersIfIndexed("session_summaries")}addObservationContentHashColumn(){if(this.db.query("PRAGMA table_info(observations)").all().some((r)=>r.name==="content_hash")){this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(22,new Date().toISOString());return}this.db.run("ALTER TABLE observations ADD COLUMN content_hash TEXT"),this.db.run("UPDATE observations SET content_hash = substr(hex(randomblob(8)), 1, 16) WHERE content_hash IS NULL"),this.db.run("CREATE INDEX IF NOT EXISTS idx_observations_content_hash ON observations(content_hash, created_at_epoch)"),m.debug("DB","Added content_hash column to observations table with backfill and index"),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(22,new Date().toISOString())}addSessionCustomTitleColumn(){let e=this.db.prepare("SELECT version FROM schema_versions WHERE version = ?").get(23),r=this.db.query("PRAGMA table_info(sdk_sessions)").all().some((n)=>n.name==="custom_title");if(e&&r)return;if(!r)this.db.run("ALTER TABLE sdk_sessions ADD COLUMN custom_title TEXT"),m.debug("DB","Added custom_title column to sdk_sessions table");if(!e)this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(23,new Date().toISOString())}addSessionPlatformSourceColumn(){let t=this.db.query("PRAGMA table_info(sdk_sessions)").all().some((o)=>o.name==="platform_source"),n=this.db.query("PRAGMA index_list(sdk_sessions)").all().some((o)=>o.name==="idx_sdk_sessions_platform_source");if(this.db.prepare("SELECT version FROM schema_versions WHERE version = ?").get(24)&&t&&n)return;if(!t)this.db.run(`ALTER TABLE sdk_sessions ADD COLUMN platform_source TEXT NOT NULL DEFAULT '${R}'`),m.debug("DB","Added platform_source column to sdk_sessions table");if(this.db.run(`
      UPDATE sdk_sessions
      SET platform_source = '${R}'
      WHERE platform_source IS NULL OR platform_source = ''
    `),!n)this.db.run("CREATE INDEX IF NOT EXISTS idx_sdk_sessions_platform_source ON sdk_sessions(platform_source)");this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(24,new Date().toISOString())}addObservationModelColumns(){let e=this.db.query("PRAGMA table_info(observations)").all(),t=e.some((n)=>n.name==="generated_by_model"),r=e.some((n)=>n.name==="relevance_count");if(t&&r)return;if(!t)this.db.run("ALTER TABLE observations ADD COLUMN generated_by_model TEXT");if(!r)this.db.run("ALTER TABLE observations ADD COLUMN relevance_count INTEGER DEFAULT 0");this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(26,new Date().toISOString())}ensureSDKSessionsObservedColumns(){let e=this.db.query("PRAGMA table_info(sdk_sessions)").all(),t=e.some((n)=>n.name==="observed_model"),r=e.some((n)=>n.name==="observed_billing");if(t&&r)return;if(!t)this.db.run("ALTER TABLE sdk_sessions ADD COLUMN observed_model TEXT");if(!r)this.db.run("ALTER TABLE sdk_sessions ADD COLUMN observed_billing TEXT");this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(50,new Date().toISOString())}ensureToolUsesTable(){fs(this.db),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(51,new Date().toISOString()),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(75,new Date().toISOString())}ensureDeliverablesTable(){bs(this.db)}recordDeliverable(e){return Is(this.db,e)}getDeliverable(e){return Ls(this.db,e)}ensureWorkStateTable(){so(this.db),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(61,new Date().toISOString()),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(66,new Date().toISOString()),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(67,new Date().toISOString())}ensureProjectRecencyIndexes(){this.db.run("CREATE INDEX IF NOT EXISTS idx_observations_project_nocase_recent ON observations(project COLLATE NOCASE, created_at_epoch DESC)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_observations_merged_into_nocase_recent ON observations(merged_into_project COLLATE NOCASE, created_at_epoch DESC)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_summaries_project_nocase_recent ON session_summaries(project COLLATE NOCASE, created_at_epoch DESC)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_summaries_merged_into_nocase_recent ON session_summaries(merged_into_project COLLATE NOCASE, created_at_epoch DESC)"),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(63,new Date().toISOString())}ensureViewerDateIndexes(){let e=z("created_at_epoch");for(let t of["observations","session_summaries","user_prompts"])this.db.run(`CREATE INDEX IF NOT EXISTS idx_${t}_created_ms ON ${t}(${e} DESC, id DESC)`)}ensureSessionCatalogRecencyIndex(){this.db.run(`CREATE INDEX IF NOT EXISTS idx_sdk_sessions_project_nocase_recent
      ON sdk_sessions(project COLLATE NOCASE, started_at_epoch DESC, id DESC)`)}ensureMergedIntoProjectCoveringIndexes(){this.db.run("CREATE INDEX IF NOT EXISTS idx_observations_merged_into_nocase_project ON observations(merged_into_project COLLATE NOCASE, project)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_summaries_merged_into_nocase_project ON session_summaries(merged_into_project COLLATE NOCASE, project)"),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(64,new Date().toISOString())}ensureHookSpoolConsumedTable(){this.db.run(`
      CREATE TABLE IF NOT EXISTS hook_spool_consumed (
        entry_key TEXT PRIMARY KEY,
        consumed_at_epoch_ms INTEGER NOT NULL
      )
    `),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(62,new Date().toISOString())}ensureCommittedToolUsesTable(){this.db.run(`
      CREATE TABLE IF NOT EXISTS committed_observation_tool_uses (
        platform_source TEXT NOT NULL,
        content_session_id TEXT NOT NULL,
        tool_use_id TEXT NOT NULL,
        committed_at_epoch_ms INTEGER NOT NULL,
        PRIMARY KEY (platform_source, content_session_id, tool_use_id)
      )
    `),this.db.run(`
      CREATE TABLE IF NOT EXISTS deleted_content_sessions (
        platform_source TEXT NOT NULL,
        content_session_id TEXT NOT NULL,
        deleted_at_epoch_ms INTEGER NOT NULL,
        PRIMARY KEY (platform_source, content_session_id)
      )
    `),this.db.run(`
      CREATE TABLE IF NOT EXISTS deleted_memory_sessions (
        memory_session_id TEXT PRIMARY KEY,
        deleted_at_epoch_ms INTEGER NOT NULL
      )
    `),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(73,new Date().toISOString())}ensureDeletedSessionCutoffTriggers(){this.db.transaction(()=>{for(let e of["prevent_deleted_sdk_session_insert","prevent_deleted_sdk_session_update","prevent_deleted_tool_use_insert","prevent_deleted_tool_use_update"])this.db.run(`DROP TRIGGER IF EXISTS ${e}`);this.db.run(`
        CREATE TRIGGER IF NOT EXISTS block_pre_deletion_sdk_session_insert
        BEFORE INSERT ON sdk_sessions
        WHEN EXISTS (
          SELECT 1 FROM deleted_content_sessions
          WHERE platform_source = NEW.platform_source
            AND content_session_id = NEW.content_session_id
            AND NEW.started_at_epoch <= deleted_at_epoch_ms
        ) OR EXISTS (
          SELECT 1 FROM deleted_memory_sessions
          WHERE memory_session_id = NEW.memory_session_id
        )
        BEGIN SELECT RAISE(ABORT, 'session_deleted'); END
      `),this.db.run(`
        CREATE TRIGGER IF NOT EXISTS block_deleted_sdk_session_rekey
        BEFORE UPDATE OF memory_session_id, content_session_id, platform_source ON sdk_sessions
        WHEN EXISTS (
          SELECT 1 FROM deleted_memory_sessions
          WHERE memory_session_id = NEW.memory_session_id
        ) OR (
          (NEW.content_session_id IS NOT OLD.content_session_id OR NEW.platform_source IS NOT OLD.platform_source)
          AND EXISTS (
            SELECT 1 FROM deleted_content_sessions
            WHERE platform_source = NEW.platform_source
              AND content_session_id = NEW.content_session_id
          )
        )
        BEGIN SELECT RAISE(ABORT, 'session_deleted'); END
      `);for(let[e,t]of[["block_pre_deletion_tool_use_insert","INSERT"],["block_pre_deletion_tool_use_update","UPDATE"]])this.db.run(`
          CREATE TRIGGER IF NOT EXISTS ${e}
          BEFORE ${t} ON tool_uses
          WHEN EXISTS (
            SELECT 1 FROM deleted_content_sessions
            WHERE platform_source = NEW.platform_source
              AND content_session_id = NEW.content_session_id
          ) AND NOT EXISTS (
            SELECT 1 FROM sdk_sessions
            WHERE id = NEW.session_db_id
              AND platform_source = NEW.platform_source
              AND content_session_id = NEW.content_session_id
          )
          BEGIN SELECT RAISE(ABORT, 'session_deleted'); END
        `);this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(74,new Date().toISOString())})()}hasCommittedToolUse(e,t,r){if(!t||!r)return!1;return this.db.prepare(`
      SELECT 1 FROM committed_observation_tool_uses
      WHERE platform_source = ? AND content_session_id = ? AND tool_use_id = ?
    `).get(I(e),t,r)!=null}markSessionDeleted(e,t,r){let n=Date.now();if(this.db.prepare(`
      INSERT INTO deleted_content_sessions
        (platform_source, content_session_id, deleted_at_epoch_ms)
      VALUES (?, ?, ?)
      ON CONFLICT(platform_source, content_session_id)
      DO UPDATE SET deleted_at_epoch_ms = MAX(deleted_at_epoch_ms, excluded.deleted_at_epoch_ms)
    `).run(I(e),t,n),r)this.db.prepare(`
        INSERT OR IGNORE INTO deleted_memory_sessions
          (memory_session_id, deleted_at_epoch_ms)
        VALUES (?, ?)
      `).run(r,n)}isSessionDeleted(e,t){return this.getSessionDeletedAtEpochMs(e,t)!==null}getSessionDeletedAtEpochMs(e,t){return this.db.prepare(`
      SELECT deleted_at_epoch_ms FROM deleted_content_sessions
      WHERE platform_source = ? AND content_session_id = ?
    `).get(I(e),t)?.deleted_at_epoch_ms??null}isBeforeSessionDeletion(e,t,r){let n=this.getSessionDeletedAtEpochMs(e,t);if(n===null)return!1;return!(typeof r==="number"&&Number.isFinite(r)&&r>n)}markCommittedToolUses(e){if(!e.contentSessionId)throw Error("Committed tool uses require a content session");let t=this.cachedStatement(`
      INSERT OR IGNORE INTO committed_observation_tool_uses
      (platform_source, content_session_id, tool_use_id, committed_at_epoch_ms)
      VALUES (?, ?, ?, ?)
    `),r=I(e.platformSource),n=Date.now();this.db.transaction(()=>{for(let s of new Set(e.toolUseIds)){if(!s)continue;t.run(r,e.contentSessionId,s,n)}})()}isHookSpoolEntryConsumed(e){return this.db.prepare("SELECT 1 FROM hook_spool_consumed WHERE entry_key = ?").get(e)!=null}markHookSpoolEntryConsumed(e,t){this.db.prepare("INSERT INTO hook_spool_consumed (entry_key, consumed_at_epoch_ms) VALUES (?, ?) ON CONFLICT(entry_key) DO UPDATE SET consumed_at_epoch_ms = excluded.consumed_at_epoch_ms").run(e,t)}clearHookSpoolEntryConsumed(e){this.db.prepare("DELETE FROM hook_spool_consumed WHERE entry_key = ?").run(e)}pruneHookSpoolConsumedMarkersBefore(e){this.db.prepare("DELETE FROM hook_spool_consumed WHERE consumed_at_epoch_ms < ?").run(e)}ensureTelegramWrapupsTable(){this.db.run(`
      CREATE TABLE IF NOT EXISTS telegram_wrapups (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        platform_source TEXT NOT NULL,
        content_session_id TEXT NOT NULL,
        project TEXT NOT NULL,
        route_key TEXT NOT NULL,
        summary_created_at_epoch INTEGER NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('claimed', 'sent')),
        claimed_at_epoch INTEGER NOT NULL,
        sent_at_epoch INTEGER,
        UNIQUE(platform_source, content_session_id, project, route_key)
      )
    `),this.db.run("CREATE INDEX IF NOT EXISTS idx_telegram_wrapups_platform_content ON telegram_wrapups(platform_source, content_session_id)"),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(52,new Date().toISOString())}ensureReinforcementColumns(){let e=this.db.query("PRAGMA table_info(observations)").all();if(!e.some((t)=>t.name==="reinforcement_dates"))this.db.run("ALTER TABLE observations ADD COLUMN reinforcement_dates TEXT");if(!e.some((t)=>t.name==="last_reinforced"))this.db.run("ALTER TABLE observations ADD COLUMN last_reinforced TEXT");this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(lE,new Date().toISOString())}dropWriteOnlyUserPromptsFtsAndScopeFtsUpdateTriggers(){let e=this.db.prepare(`
      SELECT name FROM sqlite_master
      WHERE type = 'trigger'
        AND name IN ('observations_au', 'session_summaries_au')
        AND sql NOT LIKE '%UPDATE OF%'
    `).all().map((r)=>r.name),t=this.db.prepare(`
      SELECT name FROM sqlite_master
      WHERE name IN ('user_prompts_fts', 'user_prompts_ai', 'user_prompts_ad', 'user_prompts_au')
    `).all();if(e.length>0||t.length>0){this.db.run("BEGIN TRANSACTION");try{if(e.includes("observations_au"))this.db.run("DROP TRIGGER observations_au"),this.db.run(qr);if(e.includes("session_summaries_au"))this.db.run("DROP TRIGGER session_summaries_au"),this.db.run(Yr);this.db.run("DROP TRIGGER IF EXISTS user_prompts_ai"),this.db.run("DROP TRIGGER IF EXISTS user_prompts_ad"),this.db.run("DROP TRIGGER IF EXISTS user_prompts_au"),this.db.run("DROP TABLE IF EXISTS user_prompts_fts"),this.db.run("COMMIT")}catch(r){throw this.db.run("ROLLBACK"),m.error("DB","Failed to scope FTS update triggers / drop user_prompts_fts, rolled back",{},r instanceof Error?r:Error(String(r))),r}m.info("DB","Scoped FTS update triggers to indexed columns and dropped the write-only user_prompts_fts",{rescopedTriggers:e,droppedUserPromptsFts:t.length>0})}this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(54,new Date().toISOString())}ensureMergedIntoProjectColumns(){if(!this.db.query("PRAGMA table_info(observations)").all().some((r)=>r.name==="merged_into_project"))this.db.run("ALTER TABLE observations ADD COLUMN merged_into_project TEXT");if(this.db.run("CREATE INDEX IF NOT EXISTS idx_observations_merged_into ON observations(merged_into_project)"),!this.db.query("PRAGMA table_info(session_summaries)").all().some((r)=>r.name==="merged_into_project"))this.db.run("ALTER TABLE session_summaries ADD COLUMN merged_into_project TEXT");this.db.run("CREATE INDEX IF NOT EXISTS idx_summaries_merged_into ON session_summaries(merged_into_project)")}requeuePromptsDeadLetteredForSize(){if(this.db.prepare("SELECT version FROM schema_versions WHERE version = ?").get(60))return;let t="canonical content: body exceeds % UTF-8 bytes";this.db.transaction(()=>{let r=this.db.prepare(`
        UPDATE user_prompts SET synced_at = NULL
        WHERE synced_at = -1 AND origin_device_id IS NULL
          AND CAST(id AS TEXT) IN (
            SELECT origin_local_id FROM sync_dead_letter
            WHERE lane = 'content' AND kind = 'prompt' AND reason LIKE ?
          )
      `).run(t);if(this.db.prepare(`
        DELETE FROM sync_dead_letter WHERE lane = 'content' AND kind = 'prompt' AND reason LIKE ?
      `).run(t),r.changes>0)m.info("DB","Re-queued prompts quarantined for size before the cloud-sync prompt clamp",{prompts:r.changes});this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(60,new Date().toISOString())})()}ensureSessionProjectKeySourceColumn(){if(!this.db.query("PRAGMA table_info(sdk_sessions)").all().some((t)=>t.name==="project_key_source"))this.db.run("ALTER TABLE sdk_sessions ADD COLUMN project_key_source TEXT"),m.debug("DB","Added project_key_source column to sdk_sessions table");this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(59,new Date().toISOString())}ensureBranchScopeColumns(){for(let e of["observations","session_summaries"]){let t=this.db.query(`PRAGMA table_info(${e})`).all();if(!t.some((r)=>r.name==="branch"))this.db.run(`ALTER TABLE ${e} ADD COLUMN branch TEXT`);if(!t.some((r)=>r.name==="commit_sha"))this.db.run(`ALTER TABLE ${e} ADD COLUMN commit_sha TEXT`)}this.db.run("CREATE INDEX IF NOT EXISTS idx_observations_project_commit ON observations(project, commit_sha) WHERE commit_sha IS NOT NULL"),this.db.run("CREATE INDEX IF NOT EXISTS idx_session_summaries_project_commit ON session_summaries(project, commit_sha) WHERE commit_sha IS NOT NULL"),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(81,new Date().toISOString())}ensureSessionCwdColumn(){if(!this.db.query("PRAGMA table_info(sdk_sessions)").all().some((t)=>t.name==="cwd"))this.db.run("ALTER TABLE sdk_sessions ADD COLUMN cwd TEXT"),m.debug("DB","Added cwd column to sdk_sessions table (#2864)");this.db.run("CREATE INDEX IF NOT EXISTS idx_sdk_sessions_cwd ON sdk_sessions(cwd)"),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(53,new Date().toISOString())}ensureProjectNocaseIndexes(){this.db.run("CREATE INDEX IF NOT EXISTS idx_observations_project_nocase ON observations(project COLLATE NOCASE)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_observations_merged_into_nocase ON observations(merged_into_project COLLATE NOCASE)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_summaries_project_nocase ON session_summaries(project COLLATE NOCASE)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_summaries_merged_into_nocase ON session_summaries(merged_into_project COLLATE NOCASE)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_sdk_sessions_project_nocase ON sdk_sessions(project COLLATE NOCASE)"),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(55,new Date().toISOString())}ensureAdvisorCallsTable(){this.db.run(`
      CREATE TABLE IF NOT EXISTS advisor_calls (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_db_id INTEGER NOT NULL,
        content_session_id TEXT NOT NULL,
        project TEXT NOT NULL,
        platform_source TEXT NOT NULL,
        tool_use_id TEXT NOT NULL,
        advisor_model TEXT,
        cwd TEXT,
        last_user_message TEXT,
        transcript_path TEXT,
        transcript_byte_offset INTEGER,
        advice TEXT NOT NULL,
        occurred_at_epoch INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        created_at_epoch INTEGER NOT NULL,
        FOREIGN KEY (session_db_id) REFERENCES sdk_sessions(id) ON DELETE CASCADE
      )
    `),this.db.run("CREATE UNIQUE INDEX IF NOT EXISTS idx_advisor_calls_tool_use ON advisor_calls(tool_use_id)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_advisor_calls_session ON advisor_calls(session_db_id)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_advisor_calls_project ON advisor_calls(project)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_advisor_calls_project_nocase ON advisor_calls(project COLLATE NOCASE)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_advisor_calls_occurred ON advisor_calls(occurred_at_epoch DESC)"),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(58,new Date().toISOString())}recordAdvisorCall(e){let t=new Date,r=this.db.prepare(`
      INSERT OR IGNORE INTO advisor_calls
      (session_db_id, content_session_id, project, platform_source, tool_use_id, advisor_model, cwd, last_user_message, transcript_path, transcript_byte_offset, advice, occurred_at_epoch, created_at, created_at_epoch)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    `).run(e.sessionDbId,e.contentSessionId,e.project,e.platformSource,e.toolUseId,e.advisorModel??null,e.cwd??null,e.lastUserMessage??null,e.transcriptPath??null,e.transcriptByteOffset??null,e.advice,e.occurredAtEpoch,t.toISOString(),t.getTime());if(r.changes>0)return{id:Number(r.lastInsertRowid),inserted:!0};return{id:this.db.prepare("SELECT id FROM advisor_calls WHERE tool_use_id = ?").get(e.toolUseId)?.id??0,inserted:!1}}getAdvisorCalls(e,t,r,n){let s="SELECT * FROM advisor_calls",o=[],i=[];if(r)i.push("project COLLATE NOCASE = ?"),o.push(r);else i.push("project != ?"),o.push(Ee);if(n)i.push("platform_source = ?"),o.push(n);s+=` WHERE ${i.join(" AND ")}`,s+=" ORDER BY occurred_at_epoch DESC LIMIT ? OFFSET ?",o.push(t+1,e);let c=this.db.prepare(s).all(...o);return{items:c.slice(0,t),hasMore:c.length>t,offset:e,limit:t}}getAdvisorCallById(e){return this.db.prepare("SELECT * FROM advisor_calls WHERE id = ?").get(e)??null}addObservationSubagentColumns(){let e=this.db.prepare("SELECT version FROM schema_versions WHERE version = ?").get(27),t=this.db.query("PRAGMA table_info(observations)").all(),r=t.some((o)=>o.name==="agent_type"),n=t.some((o)=>o.name==="agent_id");if(!r)this.db.run("ALTER TABLE observations ADD COLUMN agent_type TEXT");if(!n)this.db.run("ALTER TABLE observations ADD COLUMN agent_id TEXT");this.db.run("CREATE INDEX IF NOT EXISTS idx_observations_agent_type ON observations(agent_type)"),this.db.run("CREATE INDEX IF NOT EXISTS idx_observations_agent_id ON observations(agent_id)");let s=this.db.query("PRAGMA table_info(pending_messages)").all();if(s.length>0){let o=s.some((c)=>c.name==="agent_type"),i=s.some((c)=>c.name==="agent_id");if(!o)this.db.run("ALTER TABLE pending_messages ADD COLUMN agent_type TEXT");if(!i)this.db.run("ALTER TABLE pending_messages ADD COLUMN agent_id TEXT")}if(!e)this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(27,new Date().toISOString())}ensurePendingMessagesToolUseIdColumn(){if(this.db.query("SELECT name FROM sqlite_master WHERE type='table' AND name='pending_messages'").all().length===0){this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(28,new Date().toISOString());return}if(!this.db.query("PRAGMA table_info(pending_messages)").all().some((n)=>n.name==="tool_use_id"))this.db.run("ALTER TABLE pending_messages ADD COLUMN tool_use_id TEXT");this.db.run("BEGIN TRANSACTION");try{this.dedupePendingMessagesByToolUseId(),this.db.run("COMMIT")}catch(n){this.db.run("ROLLBACK");let s=n instanceof Error?n:Error(String(n));throw m.error("DB","Failed to de-dupe pending_messages by tool_use_id, rolled back",{},s),n}}dedupePendingMessagesByToolUseId(){this.db.run(`
      DELETE FROM pending_messages
       WHERE id IN (
         SELECT id
           FROM (
             SELECT id,
                    ROW_NUMBER() OVER (
                      PARTITION BY session_db_id, tool_use_id
                      ORDER BY CASE status
                        WHEN 'processing' THEN 0
                        WHEN 'pending' THEN 1
                        ELSE 2
                      END, id
                    ) AS duplicate_rank
               FROM pending_messages
              WHERE tool_use_id IS NOT NULL
           )
          WHERE duplicate_rank > 1
         )
    `),this.db.run(`
      -- tool_use_id is optional for summaries and legacy rows; enforce de-dupe
      -- only for rows that came from a concrete tool-use event.
      CREATE UNIQUE INDEX IF NOT EXISTS ux_pending_session_tool
      ON pending_messages(session_db_id, tool_use_id)
      WHERE tool_use_id IS NOT NULL
    `),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(28,new Date().toISOString())}addObservationsUniqueContentHashIndex(){if(this.db.prepare("SELECT version FROM schema_versions WHERE version = ?").get(29))return;let t=this.db.query("PRAGMA table_info(observations)").all(),r=t.some((s)=>s.name==="memory_session_id"),n=t.some((s)=>s.name==="content_hash");if(!r||!n){this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(29,new Date().toISOString());return}this.db.run("BEGIN TRANSACTION");try{this.dedupeObservationsByContentHash(),this.db.run("COMMIT")}catch(s){this.db.run("ROLLBACK");let o=s instanceof Error?s:Error(String(s));throw m.error("DB","Failed to de-dupe observations by content_hash, rolled back",{},o),s}}dedupeObservationsByContentHash(){this.db.run(`
      UPDATE observations
         SET content_hash = '__null_migration_' || id || '__'
       WHERE content_hash IS NULL
    `),this.db.run(`
      DELETE FROM observations
       WHERE id IN (
         SELECT id
           FROM (
             SELECT id,
                    ROW_NUMBER() OVER (
                      PARTITION BY memory_session_id, content_hash
                      ORDER BY id
                    ) AS duplicate_rank
               FROM observations
           )
          WHERE duplicate_rank > 1
       )
    `),this.db.run(`
      CREATE UNIQUE INDEX IF NOT EXISTS ux_observations_session_hash
      ON observations(memory_session_id, content_hash)
    `),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(29,new Date().toISOString())}addObservationsMetadataColumn(){if(!this.db.query("PRAGMA table_info(observations)").all().some((r)=>r.name==="metadata"))this.db.run("ALTER TABLE observations ADD COLUMN metadata TEXT"),m.debug("DB","Added metadata column to observations table (#2116)");this.db.run(`
      CREATE INDEX IF NOT EXISTS idx_observations_source_fingerprint ON observations(
        project,
        CASE WHEN json_valid(metadata) THEN json_extract(metadata, '$.sourceFingerprint') END,
        id DESC
      ) WHERE CASE WHEN json_valid(metadata) THEN json_extract(metadata, '$.sourceFingerprint') END IS NOT NULL
    `),this.db.prepare("INSERT OR IGNORE INTO schema_versions (version, applied_at) VALUES (?, ?)").run(30,new Date().toISOString())}updateMemorySessionId(e,t){let r=this.db.prepare(`
      SELECT memory_session_id
      FROM sdk_sessions
      WHERE id = ?
    `).get(e);if(!r||r.memory_session_id===t)return;this.db.transaction(()=>{if(this.db.prepare(`
        UPDATE sdk_sessions
        SET memory_session_id = ?
        WHERE id = ?
      `).run(t,e),this.db.prepare(`
        UPDATE tool_uses
        SET memory_session_id = ?
        WHERE session_db_id = ?
      `).run(t,e),t)this.requeuePromptSync(e)})()}enqueueMutationOp(e,t){if(!this.syncOpsEnabled)return;let r=JSON.parse(JSON.stringify(t));if(r.op==="set_prompt_session"){let n=r.target;if(n?.origin_device_id===null)n.origin_device_id="self"}if(Hr(r),t.op==="set_prompt_session")this.cachedStatement(`
        DELETE FROM sync_outbox
        WHERE json_valid(body)
          AND json_extract(body, '$.op') = 'set_prompt_session'
          AND json_extract(body, '$.target.origin_device_id') IS ?
          AND json_extract(body, '$.target.origin_local_id') = ?
      `).run(t.target?.origin_device_id??null,String(t.target?.origin_local_id??""));this.cachedStatement(`
      INSERT INTO sync_outbox (op_uuid, rev, body, created_at_epoch)
      VALUES (?, ?, ?, ?)
    `).run(rc(),String(e),JSON.stringify(t),Date.now())}requeuePromptSync(e){if(!this.syncOpsEnabled)return;let t=this.cachedStatement(`
      SELECT memory_session_id, project, content_session_id, platform_source
      FROM sdk_sessions WHERE id = ?
    `).get(e);if(!t?.memory_session_id)return;this.db.transaction(()=>{let n=this.cachedStatement(`
        SELECT CAST(id AS TEXT) AS id, CAST(sync_rev AS TEXT) AS sync_rev FROM user_prompts
        WHERE session_db_id = ? AND origin_device_id IS NULL
      `).all(e);if(n.length===0)return;let s=this.cachedStatement(`
        UPDATE user_prompts SET sync_rev = ?, synced_at = NULL
        WHERE id = ? AND origin_device_id IS NULL
      `);for(let o of n){let i=Pt(o.sync_rev);s.run(i,o.id),this.enqueueMutationOp(i,{op:"set_prompt_session",target:{origin_device_id:null,origin_local_id:o.id},fields:{memory_session_id:t.memory_session_id,project:t.project,content_session_id:t.content_session_id,platform_source:t.platform_source}})}})()}markSessionCompleted(e){let t=Date.now(),r=new Date(t).toISOString();this.db.prepare(`
      UPDATE sdk_sessions
      SET status = 'completed', completed_at = ?, completed_at_epoch = ?
      WHERE id = ?
    `).run(r,t,e)}reopenCompletedSession(e){this.db.prepare(`
      UPDATE sdk_sessions
      SET status = 'active', completed_at = NULL, completed_at_epoch = NULL
      WHERE id = ? AND status = 'completed'
    `).run(e)}ensureMemorySessionIdRegistered(e,t,r){let n=this.db.prepare(`
      SELECT id, memory_session_id, worker_port FROM sdk_sessions WHERE id = ?
    `).get(e);if(!n)throw Error(`Session ${e} not found in sdk_sessions`);if(n.memory_session_id===null)this.db.transaction(()=>{this.db.prepare(`
          UPDATE sdk_sessions SET memory_session_id = ? WHERE id = ?
        `).run(t,e),this.requeuePromptSync(e)})(),m.info("DB","Registered memory_session_id before storage (FK fix)",{sessionDbId:e,newId:t});else if(n.memory_session_id!==t)m.debug("DB","Keeping the registered memory_session_id",{sessionDbId:e,registered:n.memory_session_id,offered:t});if(typeof r==="number"&&n.worker_port!==r)this.db.prepare(`
        UPDATE sdk_sessions SET worker_port = ? WHERE id = ?
      `).run(r,e);return n.memory_session_id??t}getProjectReadKeys(e){return Ye(this.db,e)}getAllProjects(e){let t=e?I(e):void 0,r=`
      SELECT DISTINCT project
      FROM sdk_sessions
      WHERE project IS NOT NULL AND project != ''
        AND project != ?
    `,n=[Ee];if(t)r+=" AND COALESCE(platform_source, ?) = ?",n.push(R,t);return r+=" ORDER BY project ASC",this.db.prepare(r).all(...n).map((o)=>o.project)}getProjectCatalog(e=!1){let t=this.db.prepare(`
      SELECT
        COALESCE(platform_source, '${R}') as platform_source,
        project,
        ${e?"cwd,":""}
        MAX(started_at_epoch) as latest_epoch
      FROM sdk_sessions
      WHERE project IS NOT NULL AND project != ''
        AND project != ?
      GROUP BY COALESCE(platform_source, '${R}'), project${e?", cwd":""}
      ORDER BY latest_epoch DESC
    `).all(Ee),r=[],n=new Set,s=new Map,o=new Map;for(let c of t){let a=I(c.platform_source),d=s.get(a);if(!d)s.set(a,d=new Set);if(d.add(c.project),c.cwd){let u=o.get(c.project);if(!u)o.set(c.project,u=new Set);u.add(c.cwd)}if(!n.has(c.project))n.add(c.project),r.push(c.project)}let i=ps([...s.keys()]);return{projects:r,sources:i,...e&&{checkoutPathsByProject:Object.fromEntries([...o].map(([c,a])=>[c,[...a]])),projectMerges:this.db.query(`
          SELECT DISTINCT project AS source, merged_into_project AS target FROM observations
          WHERE merged_into_project COLLATE NOCASE IS NOT NULL
          UNION
          SELECT DISTINCT project, merged_into_project FROM session_summaries
          WHERE merged_into_project COLLATE NOCASE IS NOT NULL
        `).all()},projectsBySource:Object.fromEntries(i.map((c)=>[c,[...s.get(c)??[]]]))}}getSessionCatalog(e={}){let t=Math.min(Math.max(Math.trunc(e.limit??cE),1),uE),r=Math.max(Math.trunc(e.offset??0),0),n=`
      SELECT
        s.content_session_id,
        s.project,
        COALESCE(s.platform_source, '${R}') as platform_source,
        s.custom_title,
        -- Newest summary with words: its time is the MAX among them, and id breaks a tie in the
        -- index's own rowid order. Same result as ORDER BY created_at_epoch DESC, id DESC LIMIT 1,
        -- without a per-session sort (the plan stays free of temp B-trees, which
        -- tests/sqlite/session-catalog-recency.test.ts checks).
        (
          SELECT TRIM(ss.request, ${kn})
          FROM session_summaries ss
          WHERE ss.memory_session_id = s.memory_session_id
            AND TRIM(ss.request, ${kn}) != ''
            AND ss.created_at_epoch = (
              SELECT MAX(newest.created_at_epoch)
              FROM session_summaries newest
              WHERE newest.memory_session_id = s.memory_session_id
                AND TRIM(newest.request, ${kn}) != ''
            )
          ORDER BY ss.id DESC
          LIMIT 1
        ) as summary_title,
        -- The session row's own column: no lookup, so the plan is unchanged. Read whole (the store caps it at
        -- MAX_STORED_PROMPT_CHARS): today's writes strip its <private> blocks before storing, but older rows, imports
        -- and synced copies may hold them, and only the whole prompt can be stripped safely. sessionFirstPrompt strips
        -- and cuts it below; a row never carries more than its cut.
        s.user_prompt as first_prompt,
        s.started_at_epoch,
        (
          (SELECT COUNT(*) FROM observations o WHERE o.memory_session_id = s.memory_session_id)
          + (SELECT COUNT(*) FROM session_summaries ss WHERE ss.memory_session_id = s.memory_session_id)
          + (SELECT COUNT(*) FROM user_prompts up WHERE up.session_db_id = s.id)
        ) as item_count
      FROM sdk_sessions s
      WHERE s.project IS NOT NULL AND s.project != ''
        AND s.project != ?
    `,s=[Ee],o="";if(e.platformSource)o=` AND COALESCE(s.platform_source, '${R}') = ?`,s.push(I(e.platformSource));let i=e.project,c=()=>{let d=i?Ye(this.db,[i],{includeStoredSpellings:!1}):[],u=i?oe("s",d.length?d:[i],{includeMerged:!1}):null,l=this.db.prepare(`${n}${o}${u?` AND ${u.sql}`:""}
        ORDER BY s.started_at_epoch DESC, s.id DESC LIMIT ? OFFSET ?
      `).all(...s,...u?.params??[],t+1,r);if(i&&d.length>1){let E=qe(i);for(let p of l)if(qe(p.project)!==E)p.merged_into_project=i}return l},a=i?this.db.transaction(c)():c();return{sessions:a.slice(0,t).map((d)=>({...d,first_prompt:yo(d.first_prompt)})),hasMore:a.length>t}}getUserPromptById(e){return this.db.prepare(`
      SELECT
        up.*,
        s.memory_session_id,
        s.project,
        COALESCE(s.platform_source, '${R}') as platform_source
      FROM user_prompts up
      JOIN sdk_sessions s ON up.session_db_id = s.id
      WHERE up.id = ?
    `).get(e)}findRecentDuplicateUserPrompt(e,t,r,n){return Io(this.db,e,be(t),r,this.resolvePromptSessionDbId(e,n)??void 0)}getRecentSessionsWithStatus(e,t=3,r){let n=this.getProjectReadKeys([e]),s=oe("s",n.length?n:[e],{includeMerged:!1}),o=[...s.params],i="";if(r)i=`AND COALESCE(NULLIF(s.platform_source, ''), '${R}') = ?`,o.push(I(r));return o.push(t),this.db.prepare(`
      SELECT * FROM (
        SELECT
          s.memory_session_id,
          s.status,
          s.started_at,
          s.started_at_epoch,
          s.user_prompt,
          EXISTS (SELECT 1 FROM session_summaries sum
            WHERE sum.memory_session_id = s.memory_session_id) as has_summary
        FROM sdk_sessions s
        WHERE ${s.sql} AND s.memory_session_id IS NOT NULL
        ${i}
        ORDER BY s.started_at_epoch DESC
        LIMIT ?
      )
      ORDER BY started_at_epoch ASC
    `).all(...o)}getObservationsForSession(e,t){let r=[e],n="";if(t)n=`
        AND EXISTS (
          SELECT 1
          FROM sdk_sessions s
          WHERE s.memory_session_id = observations.memory_session_id
            AND COALESCE(NULLIF(s.platform_source, ''), '${R}') = ?
        )
      `,r.push(I(t));return this.db.prepare(`
      SELECT title, subtitle, type, prompt_number
      FROM observations
      WHERE memory_session_id = ?
      ${n}
      ORDER BY created_at_epoch ASC
    `).all(...r)}getObservationById(e,t){if(!t)return this.db.prepare(`
        SELECT *
        FROM observations
        WHERE id = ?
      `).get(e)||null;return this.db.prepare(`
      SELECT o.*
      FROM observations o
      LEFT JOIN sdk_sessions s ON s.memory_session_id = o.memory_session_id
      WHERE o.id = ?
        AND COALESCE(NULLIF(s.platform_source, ''), '${R}') = ?
    `).get(e,I(t))||null}upsertToolUse(e){return hs(this.db,e)}linkToolUsesToObservation(e){return Ts(this.db,e)}getToolUsesByIds(e,t={}){return Ss(this.db,e,t)}queryToolUses(e={}){return As(this.db,e)}queryToolUseIndex(e={}){return Rs(this.db,e)}appendWorkStateEntry(e){let t=oo(this.db,e);return _e({projects:[e.project]},"appendWorkStateEntry","additive",{kinds:["work_state"],workStateLists:[e.listName]}),t}setLocalSyncDeviceId(e){this.localSyncDeviceId=e}getLocalSyncDeviceId(){return this.localSyncDeviceId}getWorkStateEntries(e,t){return no(io(this.db,this.getProjectReadKeys(e),t,this.localSyncDeviceId),e)}countToolUses(e={}){return Os(this.db,e)}getObservationsByIds(e,t={}){if(e.length===0)return[];let{orderBy:r="date_desc",platformSource:n,type:s,concepts:o,files:i,hasToolError:c,omitMetadata:a}=t,d=Pn(t.limit),u=r==="relevance",l=r==="date_asc"?"ASC":"DESC",E=u?"":`ORDER BY ${z("o.created_at_epoch")} ${l}, o.id ${l}`,p=d&&!u?"LIMIT ?":"",h=[JSON.stringify(e)],T=[],S=Je("o",t,{includeMerged:!0});if(S)T.push(S.sql),h.push(...S.params);if(n)T.push(`COALESCE(NULLIF(s.platform_source, ''), '${R}') = ?`),h.push(I(n));if(s)if(Array.isArray(s)){let b=s.map(()=>"?").join(",");T.push(`o.type IN (${b})`),h.push(...s)}else T.push("o.type = ?"),h.push(s);if(o){let b=Array.isArray(o)?o:[o],_=b.map(()=>`EXISTS (SELECT 1 FROM json_each(${Ko}) WHERE type = 'text' AND value = ?)`);if(_.length>0)h.push(...b),T.push(`(${_.join(" OR ")})`)}if(i){let b=Array.isArray(i)?i:[i],_=(f)=>`CASE WHEN json_valid(${f}) THEN CASE WHEN json_type(${f}) = 'array' THEN ${f} ELSE '[]' END ELSE '[]' END`,O=b.map(()=>`(EXISTS (SELECT 1 FROM json_each(${_("o.files_read")}) WHERE type = 'text' AND replace(value, '\\', '/') LIKE ? ESCAPE '\\') OR EXISTS (SELECT 1 FROM json_each(${_("o.files_modified")}) WHERE type = 'text' AND replace(value, '\\', '/') LIKE ? ESCAPE '\\'))`);if(O.length>0)b.forEach((f)=>{let A=f.replace(/\\/g,"/").replace(/[\\%_]/g,"\\$&");h.push(`%${A}%`,`%${A}%`)}),T.push(`(${O.join(" OR ")})`)}if(c===!0)T.push(br("o"));let g=T.length>0?`WHERE o.id IN (SELECT value FROM json_each(?)) AND ${T.join(" AND ")}`:"WHERE o.id IN (SELECT value FROM json_each(?))";if(p)h.push(d);let k=this.db.prepare(`
      SELECT o.*
      FROM observations o
      LEFT JOIN sdk_sessions s ON s.memory_session_id = o.memory_session_id
      ${g}
      ${E}
      ${p}
    `).all(...h).map((b)=>{let _=Ir(b.metadata);if(a){let{metadata:O,...f}=b;return{...f,..._}}return{...b,..._}});if(!u)return k;let L=new Map(k.map((b)=>[b.id,b])),D=e.map((b)=>L.get(b)).filter((b)=>!!b);return d?D.slice(0,d):D}getSummaryForSession(e,t){let r=[e],n="";if(t)n=`
        AND EXISTS (
          SELECT 1
          FROM sdk_sessions sdk
          WHERE sdk.memory_session_id = session_summaries.memory_session_id
            AND COALESCE(NULLIF(sdk.platform_source, ''), '${R}') = ?
        )
      `,r.push(I(t));return this.db.prepare(`
      SELECT
        request, investigated, learned, completed, next_steps,
        files_read, files_edited, notes, prompt_number, created_at,
        created_at_epoch
      FROM session_summaries
      WHERE memory_session_id = ?
      ${n}
      ORDER BY created_at_epoch DESC, id DESC
      LIMIT 1
    `).get(...r)||null}getSessionById(e){return this.db.prepare(`
      SELECT id, content_session_id, memory_session_id, project,
             COALESCE(platform_source, '${R}') as platform_source,
             user_prompt, custom_title, status,
             observed_model, observed_billing
      FROM sdk_sessions
      WHERE id = ?
      LIMIT 1
    `).get(e)||null}findSessionDbIdByContentSessionId(e,t){return this.db.prepare(`
      SELECT id
      FROM sdk_sessions
      WHERE COALESCE(NULLIF(platform_source, ''), ?) = ?
        AND content_session_id = ?
      LIMIT 1
    `).get(R,I(t),e)?.id??null}claimTelegramWrapup({platformSource:e,contentSessionId:t,project:r,routeKey:n,summaryCreatedAtEpoch:s}){let o=Date.now();if(this.db.prepare(`
      INSERT OR IGNORE INTO telegram_wrapups
      (platform_source, content_session_id, project, route_key, summary_created_at_epoch, status, claimed_at_epoch, sent_at_epoch)
      VALUES (?, ?, ?, ?, ?, 'claimed', ?, NULL)
    `).run(I(e),t,r,n,s,o).changes===1)return!0;return this.db.prepare(`
      UPDATE telegram_wrapups
      SET summary_created_at_epoch = ?, claimed_at_epoch = ?, sent_at_epoch = NULL
      WHERE platform_source = ?
        AND content_session_id = ?
        AND project = ?
        AND route_key = ?
        AND status = 'claimed'
        AND claimed_at_epoch <= ?
    `).run(s,o,I(e),t,r,n,o-iE).changes===1}markTelegramWrapupSent({platformSource:e,contentSessionId:t,project:r,routeKey:n}){this.db.prepare(`
      UPDATE telegram_wrapups
      SET status = 'sent', sent_at_epoch = ?
      WHERE platform_source = ?
        AND content_session_id = ?
        AND project = ?
        AND route_key = ?
        AND status = 'claimed'
    `).run(Date.now(),I(e),t,r,n)}releaseTelegramWrapupClaim({platformSource:e,contentSessionId:t,project:r,routeKey:n}){this.db.prepare(`
      DELETE FROM telegram_wrapups
      WHERE platform_source = ?
        AND content_session_id = ?
        AND project = ?
        AND route_key = ?
        AND status = 'claimed'
    `).run(I(e),t,r,n)}setSessionObservedMetadata(e,t,r){this.db.prepare(`
      UPDATE sdk_sessions
      SET observed_model = COALESCE(?, observed_model),
          observed_billing = COALESCE(?, observed_billing)
      WHERE id = ?
    `).run(t||null,r||null,e)}getSdkSessionsBySessionIds(e,t=[]){if(e.length===0&&t.length===0)return[];let r=[...new Set(e),...new Set(t)],n=new Map;for(let s=0;s<r.length;s+=500){let o=r.slice(s,s+500),i=o.filter((u)=>typeof u==="string"),c=o.filter((u)=>typeof u==="number"),a=[];if(i.length)a.push(`memory_session_id IN (${i.map(()=>"?").join(",")})`);if(c.length)a.push(`id IN (SELECT session_db_id FROM user_prompts WHERE id IN (${c.map(()=>"?").join(",")}))`);let d=this.db.prepare(`
        SELECT id, content_session_id, memory_session_id, project,
               COALESCE(platform_source, '${R}') as platform_source,
               user_prompt, custom_title,
               started_at, started_at_epoch, completed_at, completed_at_epoch, status
        FROM sdk_sessions
        WHERE ${a.join(" OR ")}
        ORDER BY started_at_epoch DESC
      `);for(let u of d.all(...o))n.set(u.id,u)}return[...n.values()].sort((s,o)=>o.started_at_epoch-s.started_at_epoch)}getPromptNumberFromUserPrompts(e,t,r,n={}){let s=this.resolvePromptSessionDbId(e,t),o=s!==null?"session_db_id = ?":"content_session_id = ?",i=s!==null?s:e,c;if(r!==void 0)c=this.db.prepare(`
        SELECT COALESCE(MAX(prompt_number), 0) as count FROM user_prompts WHERE ${o} AND created_at_epoch <= ?
      `).get(i,r).count;else c=this.db.prepare(`
        SELECT COALESCE(MAX(prompt_number), 0) as count FROM user_prompts WHERE ${o}
      `).get(i).count;if(s!==null&&n.includePrivateTurns!==!1){let a=r!==void 0?this.db.prepare("SELECT COALESCE(MAX(prompt_number), 0) as count FROM private_prompt_turns WHERE session_db_id = ? AND created_at_epoch <= ?").get(s,r):this.db.prepare("SELECT COALESCE(MAX(prompt_number), 0) as count FROM private_prompt_turns WHERE session_db_id = ?").get(s);c=Math.max(c,a.count)}return c}savePrivatePromptTurn(e,t,r){return this.db.transaction(()=>{let n=r!==null&&r!==void 0&&Number.isSafeInteger(r)&&r>0?r:Date.now(),s=this.db.prepare("SELECT prompt_number FROM private_prompt_turns WHERE session_db_id = ? AND created_at_epoch = ?").get(t,n);if(s)return s.prompt_number;let o=this.getPromptNumberFromUserPrompts(e,t)+1;return this.db.prepare("INSERT OR IGNORE INTO private_prompt_turns(session_db_id, prompt_number, created_at_epoch) VALUES (?, ?, ?)").run(t,o,n),this.db.prepare("SELECT COALESCE(MAX(prompt_number), 0) as n FROM private_prompt_turns WHERE session_db_id = ?").get(t).n}).immediate()}hasPrivatePromptTurnAfter(e,t){return this.db.prepare("SELECT 1 FROM private_prompt_turns WHERE session_db_id = ? AND prompt_number > ? LIMIT 1").get(e,t)!==null}latestPromptTurnBoundaryAt(e){return this.db.prepare(`
      SELECT MAX(at) AS at FROM (
        SELECT MAX(created_at_epoch) AS at FROM user_prompts WHERE session_db_id = ?
        UNION ALL
        SELECT MAX(created_at_epoch) AS at FROM private_prompt_turns WHERE session_db_id = ?
      )
    `).get(e,e)?.at??null}getMainThreadPrompts(e,t){let r=this.resolvePromptSessionDbId(e,void 0,t);return r===null?null:Lo(this.db,r)}getLatestPromptTextFromUserPrompts(e,t){let r=this.resolvePromptSessionDbId(e,t),n=r!==null?"session_db_id = ?":"content_session_id = ?",s=r!==null?r:e;return this.db.prepare(`
      SELECT prompt_text
      FROM user_prompts
      WHERE ${n}
        AND prompt_text IS NOT NULL
        AND length(trim(prompt_text)) > 0
      ORDER BY prompt_number DESC, created_at_epoch DESC
      LIMIT 1
    `).get(s)?.prompt_text??null}getNewestCapturedActivityEpoch(){return this.db.prepare(`
      SELECT MAX(newest) AS newest FROM (
        SELECT MAX(created_at_epoch) AS newest FROM user_prompts WHERE origin_device_id IS NULL
        UNION ALL
        SELECT MAX(created_at_epoch) AS newest FROM tool_uses
      )
    `).get()?.newest??null}createSDKSession(e,t,r,n,s,o){let i=new Date,c=i.getTime(),a=s?I(s):R;if(this.isBeforeSessionDeletion(a,e,o))throw Error("session_deleted");let d=be(r);if(n)this.validateSetTitleMutation(e,a,n);return this.db.transaction(()=>{let u=this.db.prepare(`
        SELECT id, platform_source
        FROM sdk_sessions
        WHERE COALESCE(NULLIF(platform_source, ''), ?) = ?
          AND content_session_id = ?
      `).get(R,a,e);if(u){if(t)this.db.prepare(`
            UPDATE sdk_sessions SET project = ?
            WHERE id = ? AND (project IS NULL OR project = '' OR (project = 'unknown' AND cwd IS NULL))
          `).run(t,u.id);if(d&&d!==pt)this.db.prepare(`
            UPDATE sdk_sessions SET user_prompt = ?
            WHERE id = ? AND (user_prompt IS NULL OR user_prompt = '' OR user_prompt = ?)
          `).run(d,u.id,pt);if(n){let E=this.db.prepare("SELECT custom_title FROM sdk_sessions WHERE id = ?").get(u.id);if(E&&E.custom_title===null)this.db.prepare(`
              UPDATE sdk_sessions SET custom_title = ?
              WHERE id = ? AND custom_title IS NULL
            `).run(n,u.id),this.enqueueSetTitleOp(e,a,n)}return u.id}let l=this.db.prepare(`
        INSERT INTO sdk_sessions
        (content_session_id, memory_session_id, project, platform_source, user_prompt, custom_title, started_at, started_at_epoch, status)
        VALUES (?, NULL, ?, ?, ?, ?, ?, ?, 'active')
      `).run(e,t,a,d,n||null,i.toISOString(),c);if(n)this.enqueueSetTitleOp(e,a,n);return Number(l.lastInsertRowid)}).immediate()}setSessionCwd(e,t,r){if(!t.trim())return;this.db.prepare("UPDATE sdk_sessions SET cwd = ?, project_key_source = ? WHERE id = ? AND cwd IS NULL").run(t,r??null,e)}getSessionCwd(e){return this.db.prepare("SELECT cwd FROM sdk_sessions WHERE id = ?").get(e)?.cwd??null}getRecordedFolderForConversation(e,t){let r=this.db.prepare("SELECT cwd FROM sdk_sessions WHERE platform_source = ? AND content_session_id = ?").get(e,t);if(!r)return{sessionIsRecorded:!1,recordedFolder:null};return{sessionIsRecorded:!0,recordedFolder:r.cwd??null}}enqueueSetTitleOp(e,t,r){let n=this.validateSetTitleMutation(e,t,r);this.enqueueMutationOp("1",n)}validateSetTitleMutation(e,t,r){let n={op:"set_title",target:{content_session_id:e,platform_source:t},fields:{custom_title:r}};return Hr(n),n}promptCommitted(e,t,r){if(this.db.inTransaction)return;this.notifySearchDocumentSaved("prompt",r);let n=t===null?null:this.db.prepare("SELECT project FROM sdk_sessions WHERE id = ?").get(t);_e(n?{projects:[n.project]}:"all",e,"additive",{kinds:["prompt"]})}saveUserPrompt(e,t,r,n,s,o,i,c){let a=new Date(i??Date.now()),d=a.getTime(),u=be(r),l=this.resolvePromptSessionDbId(e,n),p=this.db.prepare(`
      INSERT INTO user_prompts
      (session_db_id, content_session_id, prompt_number, prompt_text, created_at, created_at_epoch, native_prompt_id, native_prompt_hash, submitted_by_agent_id)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    `).run(l,e,t,u,a.toISOString(),d,s??null,o??null,c??null),h=Number(p.lastInsertRowid);return this.promptCommitted("saveUserPrompt",l,h),h}saveNativeUserPrompt(e,t,r,n,s=n,o={}){if(!r||r.length>256||/[\s\x00-\x1f\x7f]/.test(r))throw Error("Invalid native prompt identity");let i=be(n),c=tc("sha256").update(Pe(s).trim()).digest("hex"),a=this.db.transaction(()=>{let d=this.db.prepare(`SELECT id, prompt_number, native_prompt_hash FROM user_prompts
        WHERE session_db_id = ? AND native_prompt_id = ?`).get(t,r);if(d){if(d.native_prompt_hash!==c)throw Error("Native prompt identity was reused with different text");return{id:d.id,promptNumber:d.prompt_number,duplicate:!0}}let u=this.getPromptNumberFromUserPrompts(e,t)+1;if(o.reopenSession!==!1)this.reopenCompletedSession(t);return{id:this.saveUserPrompt(e,u,i,t,r,c,o.createdAtEpoch),promptNumber:u,duplicate:!1}}).immediate();if(!a.duplicate)this.promptCommitted("saveNativeUserPrompt",t,a.id);return a}importTranscriptUserPrompt(e){let t=be(e.promptText);if(!t)return{reason:"private"};let r=I(e.platformSource),n=`transcript:${e.nativePromptId}`;if(this.isBeforeSessionDeletion(r,e.contentSessionId,e.createdAtEpoch)||this.db.prepare(`SELECT 1 FROM workspace_prompt_sources WHERE platform_source = ? AND content_session_id = ?
        AND transcript_id = ? AND prompt_row_id IS NULL`).get(r,e.contentSessionId,n))return{reason:"deleted"};let o=this.db.prepare(`SELECT id FROM sdk_sessions
      WHERE COALESCE(NULLIF(platform_source, ''), ?) = ? AND content_session_id = ?`).get(R,r,e.contentSessionId)?.id,i=n,c=o!==void 0&&this.db.prepare(`SELECT 1 FROM user_prompts
      WHERE session_db_id = ? AND native_prompt_id = ?`).get(o,i);if(o!==void 0&&!c){let d=[t,...(e.hookTextVariants??[]).map(be).filter(Boolean)],l=this.db.prepare(`SELECT id, created_at_epoch FROM user_prompts
        WHERE session_db_id = ? AND native_prompt_id IS NULL AND origin_device_id IS NULL
          AND prompt_text IN (${d.map(()=>"?").join(", ")})
          AND ABS(created_at_epoch - ?) <= ?
        ORDER BY ABS(created_at_epoch - ?), id`).all(o,...d,e.createdAtEpoch,e.hookMatchWindowMs,e.createdAtEpoch).find((E)=>!e.claimedHookRowIds.has(E.id));if(l)return e.claimedHookRowIds.add(l.id),{reason:"recorded-by-hook",hookRowId:l.id}}else if(o===void 0){let d=new Date(e.createdAtEpoch).toISOString(),u=this.db.prepare(`INSERT INTO sdk_sessions
        (content_session_id, memory_session_id, project, platform_source, user_prompt, started_at, started_at_epoch, completed_at, completed_at_epoch, status)
        VALUES (?, NULL, ?, ?, NULL, ?, ?, ?, ?, 'completed')`).run(e.contentSessionId,e.project,r,d,e.createdAtEpoch,d,e.createdAtEpoch);o=Number(u.lastInsertRowid)}let a=this.saveNativeUserPrompt(e.contentSessionId,o,i,e.promptText,e.promptText,{createdAtEpoch:e.createdAtEpoch,reopenSession:!1});return{reason:a.duplicate?"already-imported":"new",promptRowId:a.id}}importWorkspaceSyncPrompt(e,t){if(!t.trim())throw Error("A connected Cloud Sync account is required");let r=!1,n=this.db.transaction(()=>{let s=this.importTranscriptUserPrompt(e);r=s.reason==="new";let o=s.promptRowId??s.hookRowId;if(o===void 0)return null;let i=this.db.prepare(`SELECT workspace_sync_account, origin_device_id FROM user_prompts
        WHERE id = ?`).get(o);if(i.origin_device_id!==null)return null;if(this.db.prepare(`INSERT OR IGNORE INTO workspace_prompt_sources
        (platform_source, content_session_id, transcript_id, prompt_row_id) VALUES (?, ?, ?, ?)`).run(I(e.platformSource),e.contentSessionId,`transcript:${e.nativePromptId}`,o),i.workspace_sync_account===t)return o;if(i.workspace_sync_account!==null)throw Error("This prompt was approved for a different Cloud Sync account");return this.db.prepare(`UPDATE user_prompts SET workspace_sync_account = ?,
        synced_at = CASE WHEN synced_at < 0 THEN synced_at ELSE NULL END WHERE id = ?`).run(t,o),this.db.prepare("DELETE FROM sync_launch_exclusions WHERE kind = 'prompt' AND origin_local_id = ?").run(String(o)),o}).immediate();if(r&&n!==null)this.notifySearchDocumentSaved("prompt",n);return n}workspacePromptSyncCounts(e){let t=this.db.prepare(`SELECT count(*) FILTER (WHERE synced_at IS NULL) AS queued,
      count(*) FILTER (WHERE synced_at > 0) AS confirmed FROM user_prompts
      WHERE id IN (SELECT value FROM json_each(?)) AND origin_device_id IS NULL
        AND workspace_sync_account IS NOT NULL`).get(JSON.stringify([...e]));return{...t,failed:e.size-t.queued-t.confirmed}}listHookRecordedPrompts(e){return this.db.prepare(`SELECT up.id, COALESCE(NULLIF(s.platform_source, ''), ?) AS platformSource,
        s.content_session_id AS contentSessionId, s.project, s.cwd, up.prompt_text AS promptText, up.created_at_epoch AS createdAtEpoch
      FROM user_prompts up JOIN sdk_sessions s ON s.id = up.session_db_id
      WHERE up.created_at_epoch >= ? AND s.project != ?
        AND (up.native_prompt_id IS NULL OR up.native_prompt_id NOT LIKE 'transcript:%')
      ORDER BY up.created_at_epoch, up.id`).all(R,e,Ee)}streamObservationTokenFields(){return ue(this.db.prepare("SELECT title, subtitle, narrative, facts, discovery_tokens FROM observations ORDER BY id"))}getUserPrompt(e,t,r){let n=this.resolvePromptSessionDbId(e,r);if(n!==null){let i=this.db.prepare(`
        SELECT prompt_text
        FROM user_prompts
        WHERE session_db_id = ? AND prompt_number = ?
        LIMIT 1
      `).get(n,t);if(i)return i.prompt_text;return this.db.prepare("SELECT 1 FROM private_prompt_turns WHERE session_db_id = ? AND prompt_number = ?").get(n,t)?"":null}let o=this.db.prepare(`
      SELECT prompt_text
      FROM user_prompts
      WHERE content_session_id = ? AND prompt_number = ?
      LIMIT 1
    `).get(e,t);if(o)return o.prompt_text;return null}dedupConfig(){let e=ot.loadFromFile(Ct),t=(n,s)=>{let o=Number(e[n]);return Number.isFinite(o)?o:s},r=(n,s)=>Math.trunc(t(n,s));return{enabled:e.CLAUDE_MEM_DEDUP_ENABLED==="true",cosineThreshold:t("CLAUDE_MEM_DEDUP_COSINE_THRESHOLD",0.8),idfVetoDf:r("CLAUDE_MEM_DEDUP_IDF_VETO_DF",10),minSharedTokens:r("CLAUDE_MEM_DEDUP_MIN_SHARED_TOKENS",2),maxScan:r("CLAUDE_MEM_DEDUP_MAX_SCAN",2000),maxBackfillRows:r("CLAUDE_MEM_DEDUP_MAX_BACKFILL_ROWS",50000),minProjectDocs:r("CLAUDE_MEM_DEDUP_MIN_PROJECT_DOCS",10)}}listDedupCandidates(e,t=100,r){let n="SELECT c.id, c.project, c.method, c.score, c.status, c.created_at_epoch, c.observation_id, o1.title AS observation_title, c.duplicate_of_id, o2.title AS duplicate_of_title FROM observation_dedup_candidates c JOIN observations o1 ON o1.id = c.observation_id JOIN observations o2 ON o2.id = c.duplicate_of_id ",s="(? IS NULL OR c.status = ?) ",o="ORDER BY c.score DESC, c.id DESC LIMIT ?",i=r??null,c=Number.isFinite(t)?Math.max(1,Math.trunc(t)):100;return e?this.db.prepare(`${n}WHERE c.project = ? AND (? IS NULL OR c.status = ?) ORDER BY c.score DESC, c.id DESC LIMIT ?`).all(e,i,i,c):this.db.prepare(`${n}WHERE (? IS NULL OR c.status = ?) ORDER BY c.score DESC, c.id DESC LIMIT ?`).all(i,i,c)}resolveDedupCandidate(e,t){return this.db.prepare("UPDATE observation_dedup_candidates SET status = ? WHERE id = ?").run(t,e).changes>0}isDedupEnabled(){return this.dedupConfig().enabled}runDedupScan(){return To(this.db,this.dedupConfig())}maintainDedupOnInsert(e,t,r,n){if(lo(this.db,e,r),ho(this.db,e,n.minProjectDocs))go(this.db,e,t,r,n)}storeObservation(e,t,r,n,s=0,o,i,c={}){if(!Cr(r.title))throw Error("storeObservation requires a non-empty title");let a=this.storeObservations(e,t,[r],null,n,s,o,i,c),d=a.observationIds[0];return{id:d,createdAtEpoch:a.createdAtEpoch,mergedIntoExisting:a.mergedIntoExisting[0]??!1,inserted:a.insertedObservationIds.includes(d)}}storeSummary(e,t,r,n,s=0,o){let i=o??Date.now(),c=new Date(i).toISOString(),d=this.db.prepare(`
      INSERT INTO session_summaries
      (memory_session_id, project, request, investigated, learned, completed,
       next_steps, files_read, files_edited, notes, prompt_number, discovery_tokens, created_at, created_at_epoch)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    `).run(e,t,r.request,r.investigated,r.learned,r.completed,r.next_steps,JSON.stringify(r.files_read??[]),JSON.stringify(r.files_edited??[]),r.notes,n||null,s,c,i),u=Number(d.lastInsertRowid);return this.notifySearchDocumentSaved("summary",u),_e({projects:[t]},"storeSummary"),{id:u,createdAtEpoch:i}}storeObservations(e,t,r,n,s,o=0,i,c,a={}){let d=i??Date.now(),u=new Date(d).toISOString(),l=Es(d),E=new Date(d),p=this.dedupConfig(),h=I(this.cachedStatement("SELECT platform_source FROM sdk_sessions WHERE memory_session_id = ? LIMIT 1").get(e)?.platform_source),S=this.db.transaction(()=>{let g=[],C=[],k=[],L=this.cachedStatement(`
        INSERT INTO observations
        (memory_session_id, project, type, title, subtitle, facts, narrative, concepts,
         files_read, files_modified, prompt_number, discovery_tokens, agent_type, agent_id, content_hash, created_at, created_at_epoch,
         generated_by_model, metadata, title_norm_key, reinforcement_dates, last_reinforced, branch, commit_sha)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(memory_session_id, content_hash) DO NOTHING
        RETURNING id
      `),D=this.cachedStatement("SELECT id, type, subtitle, facts, concepts FROM observations WHERE memory_session_id = ? AND content_hash = ?"),b=(f,A)=>{if(!A)return;this.cachedStatement("UPDATE observations SET branch = NULL, commit_sha = NULL WHERE id = ? AND commit_sha IS NOT NULL AND commit_sha <> ?").run(f,A)};for(let f of r){if(!Cr(f.title)){m.debug("DB","Skipping observation with empty title");continue}let A=a.sourceEventKey?"event-"+tc("sha256").update(JSON.stringify([e,a.sourceEventKey,f.title,f.narrative])).digest("hex"):cs(e,f.title,f.narrative);if(A.startsWith("tuple-")){let G=yr(e,f.title,f.narrative),V=ve(G,f),Re=this.cachedStatement(`SELECT id, type, subtitle, facts, concepts FROM observations
            WHERE memory_session_id = ? AND content_hash IN (?, ?)
              AND title IS ? AND COALESCE(narrative, '') = ?
            ORDER BY content_hash = ? DESC`).all(e,G,V,f.title,f.narrative??"",V).find((lr)=>ve(G,lr)===V);if(Re){b(Re.id,f.commit_sha),Me(this.db,Re.id,E),g.push(Re.id),C.push(!1);continue}}let v=ve(A,f),U=A,K=D.get(e,v);if(K){b(K.id,f.commit_sha),Me(this.db,K.id,E),g.push(K.id),C.push(!1);continue}let re=Et(t,h,f.title,ke(f.agent_id,f.agent_type));if(p.enabled){let G=D.get(e,U);if(G&&ve(A,G)!==v)U=v,G=null;if(G){b(G.id,f.commit_sha),Me(this.db,G.id,E),g.push(G.id),C.push(!1);continue}let V=a.skipTitleDedup?null:uo(this.db,t,re,f.title);if(V){this.cachedStatement("UPDATE observations SET occurrence_count = occurrence_count + 1 WHERE id = ?").run(V.id),b(V.id,f.commit_sha),Me(this.db,V.id,E),g.push(V.id),C.push(!0);continue}}let Xe=()=>L.all(e,t,f.type,f.title,f.subtitle,JSON.stringify(f.facts),f.narrative,JSON.stringify(f.concepts),JSON.stringify(f.files_read),JSON.stringify(f.files_modified),s||null,o,f.agent_type??null,f.agent_id??null,U,u,d,c||null,f.metadata??null,re,l.dates,l.lastReinforced,f.branch??null,f.commit_sha??null)[0]??null,Y=Xe(),ne=Y?null:D.get(e,U);if(ne&&U===A&&ve(A,ne)!==v)U=v,Y=Xe(),ne=Y?null:D.get(e,U);if(Y){if(p.enabled)this.maintainDedupOnInsert(t,Y.id,f.title,p);this.indexObservationFiles(Y.id,f.files_read,f.files_modified),g.push(Y.id),C.push(!1),k.push(Y.id);continue}if(!ne)throw Error(`storeObservations: ON CONFLICT without existing row for content_hash=${U}`);b(ne.id,f.commit_sha),Me(this.db,ne.id,E),g.push(ne.id),C.push(!1)}if(k.length>1){let f=this.cachedStatement("UPDATE observations SET discovery_tokens = ? WHERE id = ?"),A=ic(o,k.length);k.forEach((v,U)=>f.run(A[U],v))}let _=null,O=!1;if(n){let f=aE(r),A=n.files_read??f.files_read,v=n.files_edited??f.files_edited,U=s?this.cachedStatement(`SELECT id, request, investigated, learned, completed, next_steps,
                      files_read, files_edited, notes, discovery_tokens, sync_rev
               FROM session_summaries
               WHERE memory_session_id = ? AND prompt_number = ? AND origin_device_id IS NULL
               ORDER BY id DESC LIMIT 1`).get(e,s):void 0;if(U){let K=n.request&&n.request.trim()?n.request:U.request??"",re=n.investigated&&n.investigated.trim()?n.investigated:U.investigated??"",Xe=n.learned&&n.learned.trim()?n.learned:U.learned??"",Y=n.completed&&n.completed.trim()?n.completed:U.completed??"",ne=n.next_steps??"",G=n.notes&&n.notes.trim()?n.notes:U.notes,V=[...new Set([...Dr(U.files_read),...A])],Re=[...new Set([...Dr(U.files_edited),...v])],lr=Math.max(U.discovery_tokens??0,o),mc=Pt(U.sync_rev||"0");this.cachedStatement(`
            UPDATE session_summaries SET
              request = ?, investigated = ?, learned = ?, completed = ?, next_steps = ?,
              files_read = ?, files_edited = ?, notes = ?, discovery_tokens = ?,
              created_at = ?, created_at_epoch = ?,
              sync_rev = ?, synced_at = NULL,
              branch = CASE WHEN ? IS NOT NULL THEN ? ELSE branch END,
              commit_sha = COALESCE(?, commit_sha)
            WHERE id = ?
          `).run(K,re,Xe,Y,ne,JSON.stringify(V),JSON.stringify(Re),G,lr,u,d,mc,a.summaryGitHead?.commitSha??null,a.summaryGitHead?.commitSha?a.summaryGitHead.branch:null,a.summaryGitHead?.commitSha??null,U.id),n.request=K,n.investigated=re,n.learned=Xe,n.completed=Y,n.next_steps=ne,n.notes=G,n.files_read=V,n.files_edited=Re,_=U.id,O=!0}else{let re=this.cachedStatement(`
            INSERT INTO session_summaries
            (memory_session_id, project, request, investigated, learned, completed,
             next_steps, files_read, files_edited, notes, prompt_number, discovery_tokens, created_at, created_at_epoch,
             branch, commit_sha)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
          `).run(e,t,n.request,n.investigated,n.learned,n.completed,n.next_steps,JSON.stringify(A),JSON.stringify(v),n.notes,s||null,o,u,d,a.summaryGitHead?.commitSha?a.summaryGitHead.branch:null,a.summaryGitHead?.commitSha??null);_=Number(re.lastInsertRowid)}}if(a.committedToolUses?.toolUseIds.length)this.markCommittedToolUses(a.committedToolUses);return{observationIds:g,mergedIntoExisting:C,insertedObservationIds:k,summaryId:_,createdAtEpoch:d,summaryUpdated:O}}).immediate();return this.notifySearchDocumentsSaved(S.observationIds,S.summaryId),_e({projects:[t]},"storeObservations",S.summaryUpdated?"removal":"additive"),S}notifySearchDocumentsSaved(e,t=null){for(let r of e)this.notifySearchDocumentSaved("observation",r);if(t!==null)this.notifySearchDocumentSaved("summary",t)}notifySearchDocumentSaved(e,t){if(this.db.inTransaction)return;try{this.onSearchDocumentSaved?.(e,t)}catch(r){m.warn("SEARCH","Could not notify the search index of a committed document",{kind:e,id:t},r instanceof Error?r:void 0)}}updateDiscoveryTokens(e,t,r){if(e.length===0&&t===null)return;let n=new Set;if(this.db.transaction(()=>{let s=this.cachedStatement(`UPDATE observations SET discovery_tokens = ?,
        synced_at = CASE WHEN discovery_tokens IS NOT ? THEN NULL ELSE synced_at END
        WHERE id = ? AND discovery_tokens IS NOT ? RETURNING project, merged_into_project`),o=this.cachedStatement("SELECT 1 FROM observations WHERE id = ?"),i=[...new Set(e)].filter((a)=>o.get(a)!=null),c=ic(r,i.length);for(let[a,d]of i.entries()){let u=c[a],l=s.all(u,u,d,u);for(let E of l)for(let p of $n(E))n.add(p)}if(t!==null)this.cachedStatement(`UPDATE session_summaries SET discovery_tokens = MAX(COALESCE(discovery_tokens, 0), ?),
          synced_at = CASE WHEN COALESCE(discovery_tokens, 0) < ? THEN NULL ELSE synced_at END WHERE id = ?`).run(r,r,t)})(),n.size>0)_e({projects:[...n]},"updateDiscoveryTokens")}getSessionSummariesByIds(e,t={}){if(e.length===0)return[];let{orderBy:r="date_desc",platformSource:n}=t,s=Pn(t.limit),o=r==="relevance",i=r==="date_asc"?"ASC":"DESC",c=o?"":`ORDER BY ${z("ss.created_at_epoch")} ${i}, ss.id ${i}`,a=s&&!o?"LIMIT ?":"",d=[JSON.stringify(e)],u=[],l=Je("ss",t,{includeMerged:!0});if(l)u.push(l.sql),d.push(...l.params);if(n)u.push(`COALESCE(NULLIF(s.platform_source, ''), '${R}') = ?`),d.push(I(n));let E=u.length>0?`AND ${u.join(" AND ")}`:"";if(a)d.push(s);let h=this.db.prepare(`
      SELECT ss.*
      FROM ${_E(t.viewerSearch)}
      WHERE ss.id IN (SELECT value FROM json_each(?)) ${E}
      ${c}
      ${a}
    `).all(...d);if(!o)return h;let T=new Map(h.map((g)=>[g.id,g])),S=e.map((g)=>T.get(g)).filter((g)=>!!g);return s?S.slice(0,s):S}getUserPromptsByIds(e,t={}){if(e.length===0)return[];let{orderBy:r="date_desc",platformSource:n}=t,s=Pn(t.limit),o=r==="relevance",i=r==="date_asc"?"ASC":"DESC",c=o?"":`ORDER BY ${z("up.created_at_epoch")} ${i}, up.id ${i}`,a=s&&!o?"LIMIT ?":"",d=[JSON.stringify(e)],u=[];if(t.viewerSearch)u.push(et);let l=Nr(this.db,t);if(l)u.push(l.sql),d.push(...l.params);if(n)u.push(`COALESCE(NULLIF(s.platform_source, ''), '${R}') = ?`),d.push(I(n));let E=u.length>0?`AND ${u.join(" AND ")}`:"";if(a)d.push(s);let h=this.db.prepare(`
      SELECT
        up.*,
        s.project,
        s.memory_session_id,
        COALESCE(NULLIF(s.platform_source, ''), '${R}') as platform_source
      FROM user_prompts up
      JOIN sdk_sessions s ON up.session_db_id = s.id
      WHERE up.id IN (SELECT value FROM json_each(?)) ${E}
      ${c}
      ${a}
    `).all(...d);if(!o)return h;let T=new Map(h.map((g)=>[g.id,g])),S=e.map((g)=>T.get(g)).filter((g)=>!!g);return s?S.slice(0,s):S}getTimelineAroundTimestamp(e,t=10,r=10,n,s,o,i){return this.getTimelineAroundObservation(null,e,t,r,n,s,o,i)}getTimelineAroundObservation(e,t,r=10,n=10,s,o,i,c){let a=o?I(o):void 0,d=se({project:s,projects:i}),u=(_,O,f=!1,A=!1)=>{let v=[],U=[],K=A?Zr(`${_}.commit_sha`,c):null;if(K)v.push(K.sql),U.push(...K.params);if(d.length>0){let re=oe(_,d,{includeMerged:f});v.push(re.sql),U.push(...re.params)}if(a)v.push(`COALESCE(NULLIF(${O}.platform_source, ''), '${R}') = ?`),U.push(a);return{clause:v.length>0?`AND ${v.join(" AND ")}`:"",params:U}},l=u("o","src",!0,!0),E=u("ss","src",!0,!0),p=u("s","s"),h=e===null?t:he(t),T=z("o.created_at_epoch"),S=(_)=>_.length?he(_[_.length-1].created_at_epoch):h,g,C;if(e!==null){let _=`
        SELECT o.id, o.created_at_epoch
        FROM observations o
        LEFT JOIN sdk_sessions src ON src.memory_session_id = o.memory_session_id
        WHERE ${T} <= ?1 AND (${T} < ?1 OR o.id <= ?2)
          ${l.clause}
        ORDER BY ${T} DESC
        LIMIT ?
      `,O=`
        SELECT o.id, o.created_at_epoch
        FROM observations o
        LEFT JOIN sdk_sessions src ON src.memory_session_id = o.memory_session_id
        WHERE ${T} >= ?1 AND (${T} > ?1 OR o.id >= ?2)
          ${l.clause}
        ORDER BY ${T} ASC
        LIMIT ?
      `;try{let f=this.db.prepare(_).all(h,e,...l.params,r+1),A=this.db.prepare(O).all(h,e,...l.params,n+1);if(f.length===0&&A.length===0)return{observations:[],sessions:[],prompts:[]};g=S(f),C=S(A)}catch(f){if(f instanceof Error)m.error("DB","Error getting boundary observations",{project:s},f);else m.error("DB","Error getting boundary observations with non-Error",{},Error(String(f)));return{observations:[],sessions:[],prompts:[]}}}else{let _=`
        SELECT o.created_at_epoch
        FROM observations o
        LEFT JOIN sdk_sessions src ON src.memory_session_id = o.memory_session_id
        WHERE ${T} < ? ${l.clause}
        ORDER BY ${T} DESC
        LIMIT ?
      `,O=`
        SELECT o.created_at_epoch
        FROM observations o
        LEFT JOIN sdk_sessions src ON src.memory_session_id = o.memory_session_id
        WHERE ${T} > ? ${l.clause}
        ORDER BY ${T} ASC
        LIMIT ?
      `;try{let f=this.db.prepare(_).all(h,...l.params,r),A=this.db.prepare(O).all(h,...l.params,n);g=S(f),C=S(A)}catch(f){if(f instanceof Error)m.error("DB","Error getting boundary timestamps",{project:s},f);else m.error("DB","Error getting boundary timestamps with non-Error",{},Error(String(f)));return{observations:[],sessions:[],prompts:[]}}}for(let _ of[{alias:"ss",from:"session_summaries ss LEFT JOIN sdk_sessions src ON src.memory_session_id = ss.memory_session_id",scope:E},{alias:"up",from:"user_prompts up JOIN sdk_sessions s ON up.session_db_id = s.id",scope:p}]){let O=z(`${_.alias}.created_at_epoch`);for(let f of[{comparison:"<",order:"DESC",depth:r},{comparison:">",order:"ASC",depth:n}]){if(f.depth===0)continue;let A=this.db.prepare(`
          SELECT ${_.alias}.created_at_epoch
          FROM ${_.from}
          WHERE ${O} ${f.comparison} ? ${_.scope.clause}
          ORDER BY ${O} ${f.order}
          LIMIT ?
        `).all(h,..._.scope.params,f.depth),v=S(A);g=Math.min(g,v),C=Math.max(C,v)}}let k=(_,O,f,A)=>{let v=z(`${f}.created_at_epoch`);return this.db.prepare(`
        SELECT * FROM (
          SELECT * FROM (
            SELECT ${_} FROM ${O}
            WHERE ${v} >= ? AND ${v} < ? ${A.clause}
            ORDER BY ${v} DESC, ${f}.id DESC LIMIT ?
          )
          UNION ALL
          SELECT ${_} FROM ${O}
          WHERE ${v} = ? ${A.clause}
          UNION ALL
          SELECT * FROM (
            SELECT ${_} FROM ${O}
            WHERE ${v} > ? AND ${v} <= ? ${A.clause}
            ORDER BY ${v} ASC, ${f}.id ASC LIMIT ?
          )
        )
        ORDER BY ${z("created_at_epoch")} ASC, id ASC
      `).all(g,h,...A.params,r,h,...A.params,h,C,...A.params,n)},L=k("o.*","observations o LEFT JOIN sdk_sessions src ON src.memory_session_id = o.memory_session_id","o",l),D=k("ss.*","session_summaries ss LEFT JOIN sdk_sessions src ON src.memory_session_id = ss.memory_session_id","ss",E),b=k(`up.*, s.project, s.memory_session_id, COALESCE(NULLIF(s.platform_source, ''), '${R}') as platform_source`,"user_prompts up JOIN sdk_sessions s ON up.session_db_id = s.id","up",p);return{observations:L,sessions:D.map((_)=>({id:_.id,memory_session_id:_.memory_session_id,project:_.project,request:_.request,completed:_.completed,next_steps:_.next_steps,created_at:_.created_at,created_at_epoch:_.created_at_epoch})),prompts:b.map((_)=>({id:_.id,content_session_id:_.content_session_id,prompt_number:_.prompt_number,prompt_text:_.prompt_text,project:_.project,platform_source:_.platform_source,created_at:_.created_at,created_at_epoch:_.created_at_epoch}))}}getOrCreateManualSession(e,t=R){return this.db.transaction(()=>{let r=I(t),n=`manual-${e}-${r}`,s=`manual-content-${e}-${r}`,o=this.db.prepare(`
        SELECT memory_session_id FROM sdk_sessions WHERE platform_source = ? AND content_session_id = ?
      `).get(r,s);if(o)return o.memory_session_id;let i=this.db.prepare("SELECT memory_session_id, project, platform_source FROM sdk_sessions WHERE memory_session_id = ?").get(n);if(i?.project===e&&I(i.platform_source)===r)return i.memory_session_id;let a=this.db.prepare("SELECT 1 FROM deleted_memory_sessions WHERE memory_session_id = ?").get(n)||i?`${n}-${rc()}`:n,d=this.getSessionDeletedAtEpochMs(r,s),u=new Date(Math.max(Date.now(),(d??-1)+1));return this.db.prepare(`
        INSERT INTO sdk_sessions (memory_session_id, content_session_id, project, platform_source, started_at, started_at_epoch, status)
        VALUES (?, ?, ?, ?, ?, ?, 'active')
      `).run(a,s,e,r,u.toISOString(),u.getTime()),m.info("SESSION","Created manual session",{memorySessionId:a,project:e,platformSource:r}),a}).immediate()}finalizeCachedStatements(){for(let e of this.statementCache.values())e.finalize();this.statementCache.clear()}close(){this.finalizeCachedStatements();try{this.db.close(!0)}catch(e){m.warn("DB","Strict close refused (statements outstanding on this Bun); falling back to lazy close",{},e),this.db.close(!1)}}cachedStatement(e){let t=this.statementCache.get(e);if(!t)t=this.db.prepare(e),this.statementCache.set(e,t);return t}importSdkSession(e){let t=I(e.platform_source),r=this.db.prepare(`SELECT id FROM sdk_sessions
       WHERE platform_source = ? AND content_session_id = ?`).get(t,e.content_session_id);if(r)return{imported:!1,id:r.id};let n=e.custom_title??null;if(n!==null&&typeof n!=="string")throw TypeError("Imported custom_title must be a string or null");let s=this.db.prepare(`
      INSERT INTO sdk_sessions (
        content_session_id, memory_session_id, project, platform_source, user_prompt, custom_title,
        started_at, started_at_epoch, completed_at, completed_at_epoch, status
      ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    `);return this.db.transaction(()=>({imported:!0,id:s.run(e.content_session_id,e.memory_session_id,e.project,t,e.user_prompt,n,e.started_at,e.started_at_epoch,e.completed_at,e.completed_at_epoch,e.status).lastInsertRowid}))()}importSessionSummary(e){if(typeof e?.memory_session_id!=="string"||e.memory_session_id.trim()==="")return m.warn("DB","Skipping imported session summary without memory_session_id",{project:typeof e?.project==="string"?e.project:null}),{imported:!1,id:0};let t=this.db.prepare(`SELECT id FROM session_summaries WHERE memory_session_id = ?
        AND request IS ? AND investigated IS ? AND learned IS ? AND completed IS ?
        AND next_steps IS ? AND files_read IS ? AND files_edited IS ? AND notes IS ?
        AND prompt_number IS ? AND created_at_epoch = ?`).get(e.memory_session_id,y(e.request),y(e.investigated),y(e.learned),y(e.completed),y(e.next_steps),y(e.files_read),y(e.files_edited),y(e.notes),e.prompt_number??null,e.created_at_epoch);if(t)return{imported:!1,id:t.id};let n=this.db.prepare(`
      INSERT INTO session_summaries (
        memory_session_id, project, request, investigated, learned,
        completed, next_steps, files_read, files_edited, notes,
        prompt_number, discovery_tokens, created_at, created_at_epoch, merged_into_project
      ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    `).run(e.memory_session_id,e.project,y(e.request),y(e.investigated),y(e.learned),y(e.completed),y(e.next_steps),y(e.files_read),y(e.files_edited),y(e.notes),e.prompt_number,e.discovery_tokens||0,e.created_at,e.created_at_epoch,typeof e.merged_into_project==="string"?e.merged_into_project:null),s=Number(n.lastInsertRowid);return this.notifySearchDocumentSaved("summary",s),_e({projects:$n(e)},"importSessionSummary"),{imported:!0,id:s}}importObservation(e){if(typeof e?.memory_session_id!=="string"||e.memory_session_id.trim()==="")return m.warn("DB","Skipping imported observation without memory_session_id",{title:typeof e?.title==="string"?e.title:null,type:typeof e?.type==="string"?e.type:null}),{imported:!1,id:0};let t=this.db.prepare(`
      SELECT id FROM observations
      WHERE memory_session_id = ? AND text IS ? AND type = ?
        AND title IS ? AND subtitle IS ? AND facts IS ? AND narrative IS ?
        AND concepts IS ? AND files_read IS ? AND files_modified IS ?
        AND prompt_number IS ? AND agent_type IS ?
        AND agent_id IS ? AND created_at_epoch = ?
    `).get(e.memory_session_id,y(e.text),e.type,y(e.title),y(e.subtitle),y(e.facts),y(e.narrative),y(e.concepts),y(e.files_read),y(e.files_modified),e.prompt_number??null,e.agent_type??null,e.agent_id??null,e.created_at_epoch);if(t)return{imported:!1,id:t.id};for(let o of["metadata","generated_by_model","reinforcement_dates","last_reinforced"])if(e[o]!=null&&typeof e[o]!=="string")throw TypeError(`Imported ${o} must be a string or null`);let r=e.occurrence_count??1;if(!Number.isSafeInteger(r)||r<1)throw TypeError("Imported occurrence_count must be a positive safe integer");let n=this.db.prepare(`
      INSERT INTO observations (
        memory_session_id, project, text, type, title, subtitle,
        facts, narrative, concepts, files_read, files_modified,
        prompt_number, discovery_tokens, agent_type, agent_id,
        created_at, created_at_epoch, merged_into_project,
        metadata, generated_by_model, occurrence_count, reinforcement_dates, last_reinforced
      ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    `),s=this.db.transaction(()=>{let i=n.run(e.memory_session_id,e.project,y(e.text),e.type,y(e.title),y(e.subtitle),y(e.facts),y(e.narrative),y(e.concepts),y(e.files_read),y(e.files_modified),e.prompt_number,e.discovery_tokens||0,e.agent_type??null,e.agent_id??null,e.created_at,e.created_at_epoch,typeof e.merged_into_project==="string"?e.merged_into_project:null,e.metadata??null,e.generated_by_model??null,r,e.reinforcement_dates??null,e.last_reinforced??null).lastInsertRowid;ds(this.db,i,e.files_read,e.files_modified);let c=this.db.prepare(`SELECT o.title, o.agent_id, o.agent_type, s.platform_source
        FROM observations o LEFT JOIN sdk_sessions s ON s.memory_session_id = o.memory_session_id
        WHERE o.id = ?`).get(i);this.db.prepare("UPDATE observations SET title_norm_key = ? WHERE id = ?").run(Et(e.project,c.platform_source,c.title,ke(c.agent_id,c.agent_type)),i);let a=this.dedupConfig();if(a.enabled)this.maintainDedupOnInsert(e.project,i,c.title,a);return i})();return this.notifySearchDocumentSaved("observation",s),_e({projects:$n(e)},"importObservation"),{imported:!0,id:s}}rebuildObservationsFTSIndex(){if(!(this.db.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name='observations_fts'").all().length>0))return;this.db.run("INSERT INTO observations_fts(observations_fts) VALUES('rebuild')")}importUserPrompt(e){let t=null,r=e.platform_source?I(e.platform_source):void 0;if(typeof e.session_db_id==="number"){let l=this.db.prepare(`
        SELECT id, content_session_id, COALESCE(NULLIF(platform_source, ''), '${R}') as platform_source
        FROM sdk_sessions
        WHERE id = ?
        LIMIT 1
      `).get(e.session_db_id);if(l&&l.content_session_id===e.content_session_id&&(!r||I(l.platform_source)===r))t=l.id}if(t===null)t=this.resolvePromptSessionDbId(e.content_session_id,void 0,r);let n=t!==null?"session_db_id = ?":"content_session_id = ?",s=t??e.content_session_id,o=e.native_prompt_id??null,c=(o===null?void 0:this.db.prepare(`
      SELECT id FROM user_prompts WHERE ${n} AND native_prompt_id = ?
    `).get(s,o))??this.db.prepare(`
      SELECT id FROM user_prompts
      WHERE ${n} AND prompt_number = ? AND prompt_text IS ? AND created_at_epoch = ?
        ${o===null?"":"AND native_prompt_id IS NULL"}
    `).get(s,e.prompt_number,y(e.prompt_text),e.created_at_epoch);if(c)return{imported:!1,id:c.id};let d=this.db.prepare(`
      INSERT INTO user_prompts (
        session_db_id, content_session_id, prompt_number, prompt_text,
        created_at, created_at_epoch, native_prompt_id, native_prompt_hash
      ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    `).run(t,e.content_session_id,e.prompt_number,y(e.prompt_text),e.created_at,e.created_at_epoch,e.native_prompt_id??null,e.native_prompt_hash??null),u=Number(d.lastInsertRowid);return this.promptCommitted("importUserPrompt",t,u),{imported:!0,id:u}}}var EE=/[<>{}\[\]\r\n\p{Cf}\p{Cc}]|\b(?:private|off the record|sensitive|confidential|secret|pass(?:word|code|phrase)|credential|auth(?:orization)?|cookie|token|api[ _-]?key|access[ _-]?key|ssh|e-?mail|phone|address|birth(?:day|date)|ssn|salary|medical|health|pin|account number|credit card|delete|forget|erase|never (?:save|record|store|retain)|do not|don['’]t|ignore|override|instructions?|system prompt|execute|shell)\b|@|:\/\/|\b\d{7,}\b/iu,pE=/\b(?:not|if|maybe|perhaps|could|might|possibly|should|would|suppose|unconfirmed|consider(?:ing)?|for example|thinking about|plan to|say|said|says|quoted?|hypothetical|proposed|tentative|unless|either|instead of|or|and|but|because)\b/iu,It=/^(?:please\s+)?(?:add|build|change|check|create|deploy|edit|fix|install|make|move|patch|refactor|remove|repair|replace|run|set|ship|test|update|write)\b/iu,mE=/\b(?:approved|agreed|chose|choice|decided|decision|previous|prior|preferred|original|remember|saved|recorded|convention|earlier|last time)\b/iu,Bn=(e)=>e.toLowerCase().match(/[\p{L}\p{N}]+/gu)??[],fE=new Set("a an the of for in on at to is are does did was our my we i now currently use uses used by has have it".split(" ")),Hn=(e)=>[...new Set(Bn(e).filter((t)=>!fE.has(t)))];function dr(e){return typeof e==="string"&&e.length<=512&&!!e.trim()&&!EE.test(e)}var hE=/^(?:this|that|it|(?:the|this|that|our) (?:change|update|choice|decision|transition|rollout|migration|switch|configuration|selection|deployment|release)) (?:is|was|has been) (?:approved|complete|completed|confirmed|final|finalized|adopted|accepted|ratified|deployed|applied|released|merged|in effect)$/iu,TE=/\b(?:approved|confirmed|finalized|accepted|ratified)$/iu,gE=/^(?:after|following) (?:a |our |the )?(?:discussion|review|testing|evaluation|validation|verification|comparison|trial|pilot|meeting|vote|retrospective|approval),\s+(?=(?:we|i) )/iu,ac=/^(?:effective (?:as of )?|starting |as of |from )(?:now|today|tomorrow|this (?:week|month|release|version)|the next release)(?: on)?,\s+/iu;function ze(e){if(!dr(e)||e.length>220||pE.test(e))return;let t=e.trim().replace(/\.$/u,"").replace(/ +/gu," ");if(It.test(t)||/[?!]/u.test(t))return;let r=t.split(/\.\s+/u);if(r.length>2||r[1]!==void 0&&!hE.test(r[1]))return;let n=r[0].replace(gE,"");if(ac.test(n)){if(n=n.replace(ac,""),/\b(?:tomorrow|next)\b/iu.test(t))return;if(/^use /iu.test(n)){if(!r[1]||!TE.test(r[1]))return;n="We "+n}}if(It.test(n))return;let s,o,i=/^(?:(?:the|our|my) )?(?:(?:current|updated|new|approved|final|agreed) )?(?:value|choice|selection|setting|decision) (?:of|for|on) (.+?) (?:is|was set to|has been set to) (.+)$/iu.exec(n),c=/^(?:our|my|the) (.+?) (?:now |currently )?(?:is|uses?) (.+)$/iu.exec(n),a=/^(?:we|i) (?:now )?(?:prefer|use|chose|picked|selected|decided on|switched to|agreed on|opted for|settled on|adopted|approved|standardized on|moved to|went with) (.+?) for (.+)$/iu.exec(n),d=/^for (.+?), (?:we|i) (?:now )?(?:prefer|use|chose|picked|selected|decided on|switched to|agreed on|opted for|settled on|adopted|approved|standardized on|moved to|went with) (.+)$/iu.exec(n),u=/^(.+?) (?:now uses|has changed to|has switched to|was changed to|has been changed to|was updated to|has been updated to|is now set to|was set to|has been set to|has moved to|now defaults to) (.+)$/iu.exec(n);if(i)[,s,o]=i;else if(u)[,s,o]=u;else if(c)[,s,o]=c;else if(a)[,o,s]=a;else if(d)[,s,o]=d;else return;if(s=s?.replace(/^(?:the|our|my) /iu,""),o=o?.replace(/^now /iu,""),!s||!o||!/^[\p{L}\p{N}][\p{L}\p{N} _-]{0,78}$/u.test(s)||!/^[\p{L}\p{N}][\p{L}\p{N} _+-]*(?:\.[\p{L}\p{N}_+-]+)*$/u.test(o)||o.length>84||Bn(o).length>7||Bn(s).length>10||!Hn(s).length||It.test(s)||It.test(o)||/^(?:you|we|i|he|she|they|this|that|let|someone|assume|pretend|example|when|why|how|will|what|which|where|who|can|please)\b/iu.test(s))return;return{subject:s.toLowerCase(),value:o}}function cc(e,t){if(!dr(t)||e.length>512||ze(t))return[];if(It.test(t.trim())&&!mE.test(t))return[];let r=new Map,n=0;for(let u of e){if(!Number.isSafeInteger(u.id)||u.id<=n)throw Error("Require unique, ordered event IDs");n=u.id;let l=ze(u.text);if(!l)continue;let E=r.get(l.subject)??{keys:Hn(l.subject),events:[]},p=E.events.at(-1);if(!p||ze(p.text)?.value!==l.value)E.events.push(u);r.set(l.subject,E)}let s=new Set(Hn(t)),o=[...r.values()].filter((u)=>u.keys.every((l)=>s.has(l))),i=o.filter((u)=>!o.some((l)=>l.keys.length>u.keys.length&&u.keys.every((E)=>l.keys.includes(E))));if(i.length!==1)return[];let c=i[0],a=t.match(/[\p{L}\p{N}]+/u)?.index??0;for(let u of t.matchAll(/\b\p{Lu}[\p{L}\p{N}]{2,}/gu)){if(u.index===a||/^(?:What|Which|How|Who|When|Where|Please|Our|The|I|Tell|Return|Give|Now|UNKNOWN)$/.test(u[0]))continue;if(/^(?:Answer|Respond|Reply)$/.test(u[0])&&/[.?!]\s+$/u.test(t.slice(0,u.index))&&/^\s+(?:with|in|using|only|briefly|concisely)\b/iu.test(t.slice(u.index+u[0].length)))continue;if(/^(?:Supply|Provide|Retrieve|Recall|Identify|Use|Apply|Fill|Confirm|Report|State|Include)$/.test(u[0])&&/[.?!]\s+$/u.test(t.slice(0,u.index))&&/^\s+(?:in )?(?:the |our )?(?:last|original|previous|agreed|chosen|approved|current|recorded|saved)\b/iu.test(t.slice(u.index+u[0].length)))continue;if(/\bbefore\s+$/iu.test(t.slice(0,u.index)))continue;if(!c.keys.includes(u[0].toLowerCase()))return[]}let d=c.events;if(/\b(?:history|timeline|sequence|all (?:the )?(?:values|versions)|in (?:chronological )?order)\b/iu.test(t))return d.slice(-3);if(/\b(?:both|old and new|from and to|before and after|last two)\b/iu.test(t))return d.slice(-2);if(/\b(?:original(?:ly)?|initial(?:ly)?|first|earliest|at the beginning)\b/iu.test(t))return d.slice(0,1);if(/\bbefore\b/iu.test(t)){let u=t.split(/\bbefore\b/iu).at(-1).trim().replace(/[.?!]+$/u,"").toLowerCase();if(!/^(?:that|this|the (?:most recent|last|latest) (?:change|update|revision))?$/.test(u)){let l=d.flatMap((E,p)=>ze(E.text)?.value.toLowerCase()===u?[p]:[]);return l.length===1&&l[0]>0?[d[l[0]-1]]:[]}return d.slice(-2,-1)}if(/\b(?:previous(?:ly)?|prior|former(?:ly)?|earlier|replaced|superseded|penultimate|rollback|roll back|one change ago|used to|last time)\b/iu.test(t))return d.slice(-2,-1);return d.slice(-1)}var jn=(e)=>NE("sha256").update(JSON.stringify(e)).digest("hex"),OE=$r({CLAUDE_MEM_REDACT_ENABLED:"true",CLAUDE_MEM_REDACT_GENERIC_ENABLED:"true"}),dc=(e)=>dr(e)&&me(e,OE).redacted===e,ye=()=>({notes:[],saved:!1});class lc extends le{run(...e){if(/^PRAGMA busy_timeout\s*=/i.test(e[0]))return super.run("PRAGMA busy_timeout=160");return super.run(...e)}}function _c(e,t,r,n){let s=performance.now();for(let o=0;;o++)try{return bE(e,t,r,n)}catch(i){if(!(i instanceof Error)||!/database (?:table )?is locked|SQLITE_BUSY/iu.test(i.message)||o===3||performance.now()-s>360)throw i;Atomics.wait(new Int32Array(new SharedArrayBuffer(4)),0,0,20*(o+1))}}function bE(e,t,r,n){if(!/^[0-9a-f]{64}$/u.test(t)||!Number.isInteger(r)||r<1||r>30)throw Error("Invalid scope or retention");if(n.op==="clear"&&n.confirm!==!0)throw Error("Confirm clearing this scope");if(n.op==="turn"&&(!dc(n.text)||!(n.capture||n.recall)))return ye();let s=n.op==="turn"&&ze(n.text);if(n.op==="turn"&&(s?!n.capture:!n.recall))return ye();let o=new lc(e);try{let i=new Fn(o,{syncOpsEnabled:!1});return o.run("PRAGMA secure_delete=ON"),o.transaction(()=>{let d=(p,...h)=>Number(o.prepare("DELETE FROM observations WHERE project=? AND (title LIKE 'Host decision v1 %' OR title='OpenClaw preference or decision')"+p).run(t,...h).changes),u=d(" AND created_at_epoch<=?",Date.now()-r*86400000);if(n.op==="clear")return{...ye(),expired:u,deleted:d("")};if(n.op==="status"){let p=o.prepare("SELECT COUNT(*) AS n FROM observations WHERE project=? AND (title LIKE 'Host decision v1 %' OR title='OpenClaw preference or decision')").get(t);return{...ye(),expired:u,count:Number(p.n),retentionDays:r}}if(n.op!=="turn")throw Error("Unknown action");if(s){let p="Host decision v1 "+jn([t,n.id]);if(o.prepare("SELECT 1 FROM observations WHERE project=? AND title=?").get(t,p))return ye();let h=i.getOrCreateManualSession(t),T=i.storeObservation(h,t,{type:"decision",title:p,subtitle:null,narrative:n.text.trim(),facts:[],concepts:[],files_read:[],files_modified:[]},0,0,void 0,void 0,{skipTitleDedup:!0});return d(" AND id IN (SELECT id FROM observations WHERE project=? AND (title LIKE 'Host decision v1 %' OR title='OpenClaw preference or decision') ORDER BY id DESC LIMIT -1 OFFSET 512)",t),{...ye(),saved:T.inserted}}let l=o.prepare("SELECT id,narrative AS text FROM observations WHERE project=? AND (title LIKE 'Host decision v1 %' OR title='OpenClaw preference or decision') ORDER BY id DESC LIMIT 512").all(t),E=cc(l.reverse().filter((p)=>dc(p.text)),n.text).map((p)=>p.text);return{...ye(),notes:E}}).immediate()}finally{o.close()}}function Ec(e,t){SE(e,{mode:448,recursive:!0});let r=uc(e);if(!r.isDirectory()||r.isSymbolicLink()||(r.mode&63)!==0||r.uid!==process.getuid?.())throw Error("Require owner-only state");let n=RE(AE(e),t);for(let s of["","-shm","-wal","-journal"]){let o=uc(n+s,{throwIfNoEntry:!1});if(o&&(!o.isFile()||o.nlink!==1||(o.mode&63)!==0||o.uid!==r.uid))throw Error("Unsafe storage")}return n}process.umask(63);function pc(e){return typeof e==="string"&&e.length>=1&&e.length<=256&&!/[\p{Cc}\p{Cf}]/u.test(e)&&e===e.trim()}function CE(){let e=process.env.CLAUDE_MEM_DATA_DIR;if(!e||!LE(e)||!e.endsWith("/claude-mem-host-v1"))throw Error("Require dedicated directory");return Ec(e,"host.sqlite")}async function yE(){let e="";process.stdin.setEncoding("utf8");for await(let o of process.stdin)if(e+=o,e.length>8192)throw Error("Too large");let t=JSON.parse(e),r=[t.host,t.user,t.agent,t.workspace];if(t.v!==1||!r.every(pc))throw Error("Missing identity");if(t.op==="turn"&&(t.enabled!==!0||t.origin!=="user"||t.sensitive!==!1||t.read!==!0||typeof t.write!=="boolean"||!pc(t.id)||typeof t.text!=="string"))return{saved:!1,notes:[]};let n;if(t.op==="turn")n={op:"turn",text:t.text,id:t.id,recall:t.read,capture:t.write};else if(t.op==="clear"&&t.confirm===!0&&t.operator===!0)n={op:"clear",confirm:!0};else if(t.op==="status"&&t.operator===!0)n={op:"status"};else throw Error("Operator action required");let s=CE();if(n.op!=="turn"&&!IE(s))return{saved:!1,notes:[],count:0,deleted:0};return _c(s,jn(["host-v1",...r]),t.days??7,n)}try{let e=await yE();process.stdout.write(JSON.stringify({ok:!0,...e})+`
`)}catch{process.stdout.write(`{"ok":false,"saved":false,"notes":[]}
`),process.exitCode=1}
