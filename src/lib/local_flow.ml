(** Local scalar data flow. Split statements into ordered reads and writes.
    An exit is observable, including the end of a PLC scan. The general CFG
    contains whole expressions and call parameters, not these ordered events. *)
open IECCheckerCore
module S = Syntax
module V = S.VarDecl
module TI = Tok_info
module Names = Set.Make (String)
module Flags = Map.Make (String)

type storage = Automatic | Cyclic | Output
type target = { key : string; label : string; storage : storage; initial : bool }
type action =
  | Assume of string * bool
  | Literal of string * bool
  | Partial of string
  | Read of string * TI.t
  | Write of string * TI.t * bool  (* explicit assignment candidate *)
  | Split of TI.t * string
  | Join
  | End
type node = { id : int; action : action; mutable succ : node list }
type graph = { start : node; size : int; escaped : Names.t; flags : Names.t }

let target is_function d =
  let local = if is_function then Automatic else Cyclic in
  let storage = match V.get_attr d with
    | Some V.VarTemp -> Some Automatic
    | Some (V.Var (None | Some V.QNonRetain)) -> Some local
    | Some (V.VarOut (None | Some V.QNonRetain)) -> Some Output
    | _ -> None
  in
  match storage, V.get_located_at d, V.get_ty_spec d with
  | Some storage, None, Some (S.DTyDeclSingleElement (S.DTySpecElementary _, init)) ->
    let key = V.get_var_name d and ti = V.get_var_ti d in
    let label = if ti.raw = "" then key else ti.raw in
    Some { key; label; storage; initial = Option.is_some init }
  | _ -> None

let rec integer = function
  | S.ExprConstant (_, S.CInteger (_, _, i)) -> Some i
  | S.ExprUn (_, S.NEG, e) -> Option.map Int.neg (integer e)
  | _ -> None

let build decls stmts =
  let count = ref 0 and escaped = ref Names.empty and passed = ref Names.empty in
  let flags = List.fold_left (fun set d ->
    match target false d, V.get_ty_spec d with
    | Some { key; storage = (Automatic | Cyclic); _ },
      Some (S.DTyDeclSingleElement (S.DTySpecElementary S.BOOL, _)) -> Names.add key set
    | _ -> set) Names.empty decls in
  let flag v = S.VarUse.get_path v = [] && Names.mem (S.VarUse.get_name v) flags in
  let expose = function
    | S.ExprVariable (_, v) when flag v -> passed := Names.add (S.VarUse.get_name v) !passed
    | _ -> () in
  let make action succ =
    let id = !count in incr count; { id; action; succ }
  in
  let stop = make End [] in
  let escape s = escaped := Names.add (S.SymVar.get_name s) !escaped in
  List.iter (fun d -> match V.get_ty_spec d with
    | Some (S.DTyDeclRefType (_, _, Some (S.RefSymVar s))) -> escape s
    | _ -> ()) decls;
  let index_reads ti v next =
    match S.VarUse.get_loc v with
    | S.VarUse.DirVar _ -> next
    | S.VarUse.SymVar s ->
      List.fold_right (fun k n -> make (Read (k, ti)) [n]) (S.SymVar.get_index_reads s) next
  in
  let read ti v next =
    index_reads ti v (make (Read (S.VarUse.get_name v, ti)) [next])
  in
  let store explicit lhs next =
    match lhs with
    | S.ExprVariable (ti, v) when S.VarUse.get_path v = [] ->
      make (Write (S.VarUse.get_name v, ti, explicit)) [next]
    | _ -> next
  in
  let rec expr e next = match e with
    | S.ExprConstant (_, S.CPointer (_, S.RefSymVar s)) -> escape s; next
    | S.ExprConstant _ -> next
    | S.ExprVariable (ti, v) -> read ti v next
    | S.ExprUn (_, _, a) -> expr a next
    | S.ExprBin (_, a, _, b) -> expr a (expr b next)
    | S.ExprFuncCall (_, s) -> call s next
  and address lhs next = match lhs with
    | S.ExprVariable (_, v) when S.VarUse.get_path v = [] -> next
    | S.ExprVariable (ti, v) ->
      index_reads ti v (make (Partial (S.VarUse.get_name v)) [next])
    | _ -> expr lhs next
  and call s next = match s with
    | S.StmFuncCall (ti, _, args) ->
      (* Evaluate every input and output address before updating any => target.
         A formal parameter name is never a read or a write of a local. *)
      let after = List.fold_right (fun (p : S.func_param_assign) n ->
        match p.stmt with
        | S.StmExpr (_, S.ExprBin (_, _, S.SENDTO, dest)) -> store false dest n
        | _ -> n) args next in
      let after = match List.find_opt (fun (p : S.func_param_assign) ->
          p.name = Some "EN") args with
        | None -> after
        | Some { stmt = S.StmExpr (_, S.ExprBin (_, _, S.ASSIGN,
                   S.ExprConstant (_, S.CBool (_, b)))); _ } -> if b then after else next
        | Some _ when after != next -> make (Split (ti, "enable")) [after; next]
        | Some _ -> after in
      List.fold_right (fun (p : S.func_param_assign) n ->
        match p.stmt with
        | S.StmExpr (_, S.ExprBin (_, _, S.SENDTO, dest)) -> address dest n
        | S.StmExpr (_, S.ExprBin (_, _, S.ASSIGN, actual)) -> expose actual; expr actual n
        | S.StmExpr (_, actual) -> expose actual; expr actual n
        | _ -> n) args after
    | _ -> next
  in
  let rec block brk cont body next = List.fold_right (stmt brk cont) body next
  and test brk cont kind ti cond yes no =
    match cond with
    | S.StmExpr (_, S.ExprConstant (_, S.CBool (_, b))) -> if b then yes else no
    | _ ->
      let refine value next =
        let assume v b = make (Assume (S.VarUse.get_name v, b)) [next] in
        match cond with
        | S.StmExpr (_, S.ExprVariable (_, v)) when flag v -> assume v value
        | S.StmExpr (_, S.ExprUn (_, S.NOT, S.ExprVariable (_, v))) when flag v ->
          assume v (not value)
        | _ -> next in
      stmt brk cont cond (make (Split (ti, kind)) [refine true yes; refine false no])
  and stmt brk cont s next =
    let seq = block brk cont in
    match s with
    | S.StmExpr (_, S.ExprBin (_, lhs, S.ASSIGN, rhs)) ->
      let after = match lhs, rhs with
        | S.ExprVariable (_, v), S.ExprConstant (_, S.CBool (_, b)) when flag v ->
          make (Literal (S.VarUse.get_name v, b)) [next]
        | _ -> next in
      expr rhs (address lhs (store true lhs after))
    | S.StmExpr (_, e) -> expr e next
    | S.StmFuncCall _ -> call s next
    | S.StmIf (ti, cond, body, elsifs, otherwise) ->
      let other = List.fold_right (fun clause n -> match clause with
        | S.StmElsif (t, c, b) -> test brk cont "elsif" t c (seq b next) n
        | _ -> n) elsifs (seq otherwise next) in
      test brk cont "if" ti cond (seq body next) other
    | S.StmCase (ti, select, cases, default) ->
      let arms = List.map (fun (c : S.case_selection) -> seq c.body next) cases in
      stmt brk cont select (make (Split (ti, "case")) (arms @ [seq default next]))
    | S.StmWhile (ti, cond, body) ->
      let head = make Join [] in
      head.succ <- [test brk cont "while" ti cond (block next head body head) next];
      head
    | S.StmRepeat (ti, body, cond) ->
      let tail = make Join [] in
      let first = block next tail body tail in
      tail.succ <- [test brk cont "repeat" ti cond next first];
      first
    | S.StmFor (ti, ctrl, body) ->
      let head = make Join [] in
      let loop = match ctrl.assign with
        | S.StmExpr (_, S.ExprBin (_, lhs, S.ASSIGN, init)) ->
          let counter = expr lhs head in
          let first = block next counter body counter in
          let branch = make (Split (ti, "for")) [first; next] in
          head.succ <- [expr ctrl.range_end (expr ctrl.range_step branch)];
          (* A constant range can have a guaranteed first iteration or be
             empty. Only later iterations use the back edge. *)
          let entry = match integer init, integer ctrl.range_end, integer ctrl.range_step with
            | Some a, Some b, Some step when step <> 0 ->
              expr lhs (if (if step > 0 then a <= b else a >= b) then first else next)
            | _ -> counter in
          stmt brk cont ctrl.assign entry
        | _ -> next in
      loop
    | S.StmContinue _ -> cont
    | S.StmExit _ -> brk
    | S.StmReturn _ -> stop
    | S.StmEmpty _ | S.StmElsif _ -> next
  in
  let start = block stop stop stmts stop in
  { start; size = !count; escaped = !escaped;
    flags = Names.diff flags (Names.union !passed !escaped) }

let storage_name = function
  | Automatic -> "automatic" | Cyclic -> "cyclic" | Output -> "output"

let warn rule var (ti : TI.t) extra message =
  let fields = ["variable", `String var.label; "storage", `String (storage_name var.storage)] in
  let context = Yojson.Safe.to_string (`Assoc (fields @ extra)) in
  Warn.mk ~context ti.linenr ti.col rule (Printf.sprintf "Variable '%s' %s" var.label message)

let reachable g =
  let seen = Array.make g.size false in
  let rec visit acc = function
    | [] -> acc
    | n :: rest when seen.(n.id) -> visit acc rest
    | n :: rest ->
      seen.(n.id) <- true;
      visit (n :: acc) (n.succ @ rest)
  in
  visit [] [g.start]

(* A definite overwrite requires every continuation to reach a whole write
   before any read, exit or potentially nonterminating cycle. During the DFS
   a pending node returns None, so an unproved cycle cannot justify a warning. *)
let overwrites g nodes var =
  let memo = Array.make g.size None in
  let rec must n =
    match memo.(n.id) with
    | Some result -> result
    | None ->
      memo.(n.id) <- Some None;
      let result = match n.action with
        | End -> None
        | Partial k | Read (k, _) when k = var.key -> None
        | Write (k, ti, _) when k = var.key -> Some [ti.TI.linenr]
        | _ -> successors n.succ
      in
      memo.(n.id) <- Some result;
      result
  and successors = function
    | [] -> None
    | [n] -> must n
    | n :: rest ->
      match must n, successors rest with
      | Some a, Some b -> Some (List.sort_uniq Int.compare (a @ b))
      | _ -> None
  in
  List.filter_map (fun n -> match n.action with
    | Write (k, ti, true) when k = var.key ->
      Option.map (fun lines ->
        let sites = `List (List.map (fun i -> `Int i) lines) in
        warn "DeadStore" var ti ["overwrite_lines", sites]
          "is overwritten on every path before its value is read")
        (successors n.succ)
    | _ -> None) nodes

(* Recheck candidate reads on paths that have yet to write the target.
   Keep a Boolean fact only when all incoming paths agree. A direct test
   of a known local flag can then rule out a contradictory branch. Never
   apply this refinement to escaped flags or actual call arguments. *)
let without_write g key =
  let before = Array.make g.size None and todo = Queue.create () in
  let join n env =
    let enqueue facts = before.(n.id) <- Some facts; Queue.add n todo in
    match before.(n.id) with
    | None -> enqueue env
    | Some old ->
      let common = Flags.filter (fun k b -> Flags.find_opt k env = Some b) old in
      if Flags.cardinal common < Flags.cardinal old then enqueue common
  in
  join g.start Flags.empty;
  while not (Queue.is_empty todo) do
    let n = Queue.take todo in
    let env = Option.get before.(n.id) in
    let pass facts = List.iter (fun m -> join m facts) n.succ in
    match n.action with
    | Write (k, _, _) when k = key -> ()
    | Write (k, _, _) | Partial k -> pass (Flags.remove k env)
    | Literal (k, b) when Names.mem k g.flags -> pass (Flags.add k b env)
    | Assume (k, b) when Names.mem k g.flags ->
      if Flags.find_opt k env <> Some (not b) then pass (Flags.add k b env)
    | _ -> pass env
  done;
  fun n -> Option.is_some before.(n.id)

(* Three reachability facts form a finite lattice. A node is processed at most
   three times for this variable. Report only the first unassigned read on a path.
   For cyclic locals require a competing path with an explicit write. *)
let reads g nodes var =
  if var.initial || var.storage = Output then [] else
  let possible = lazy (without_write g var.key) in
  let missing = 1 and defined = 2 and observed = 4 in
  let facts = Array.make g.size 0 and guard = Array.make g.size [] in
  let assigned = Array.make g.size ([], None) in
  let queue = Queue.create () in
  let add n fact path write =
    if facts.(n.id) land fact = 0 then begin
      facts.(n.id) <- facts.(n.id) lor fact;
      if fact = missing then guard.(n.id) <- path;
      if fact = defined then assigned.(n.id) <- (path, write);
      Queue.add (n, fact, path, write) queue
    end
  in
  add g.start missing [] None;
  while not (Queue.is_empty queue) do
    let n, fact, path, write = Queue.take queue in
    let pass state at = List.iter (fun m -> add m state path at) n.succ in
    match n.action with
    | Write (k, ti, _) when k = var.key -> pass defined (Some ti.TI.linenr)
    | Read (k, _) when k = var.key && fact = missing -> pass observed None
    | Partial k when k = var.key -> pass observed None
    | Split (ti, kind) ->
      let last = List.length n.succ - 1 in
      List.iteri (fun i m ->
        let edge = if kind = "case" then
            (if i = last then "default" else "arm_" ^ string_of_int (i + 1))
          else if i = 0 then "true" else "false" in
        add m fact ((n.id, ti.TI.linenr, kind, edge) :: path) write) n.succ
    | _ -> pass fact write
  done;
  (* Compare two structural witnesses. Do not blame an unrelated IF between
     their join and the read just because it happens to be the last test. *)
  let witness id =
    let path, write = assigned.(id) in
    let rec difference a b = match a, b with
      | x :: xs, y :: ys when x = y -> difference xs ys
      | (_, line, kind, edge) :: _, _ ->
        ["branch_line", `Int line; "branch_kind", `String kind; "branch_edge", `String edge]
      | [], _ -> [] in
    match write with
    | None -> []
    | Some line -> ("write_line", `Int line) ::
        difference (List.rev guard.(id)) (List.rev path)
  in
  List.filter_map (fun n -> match n.action with
    | Read (k, ti) when k = var.key && facts.(n.id) land missing <> 0 &&
        (var.storage = Automatic || facts.(n.id) land defined <> 0) &&
        (Names.is_empty g.flags || Lazy.force possible n) ->
      let extra = witness n.id in
      let msg = if var.storage = Cyclic then
          "may use a previous scan's value on a path without a local write"
        else "may be read before an explicit write on a path through this invocation" in
      Some (warn "ReadBeforeWrite" var ti extra msg)
    | _ -> None) nodes

let analyze f is_function decls stmts =
  let vars = List.filter_map (target is_function) decls in
  let g = build decls stmts in
  let nodes = reachable g in
  let used = List.fold_left (fun set n -> match n.action with
    | Read (k, _) | Write (k, _, _) -> Names.add k set
    | _ -> set) Names.empty nodes in
  List.concat_map (fun var ->
    if Names.mem var.key g.escaped || not (Names.mem var.key used) then []
    else f g nodes var) vars

let detector id name summary f : Detector.t =
  let check (i : Detector.inputs) =
    let cfg = Config.get () in
    if not (cfg.local_dataflow || List.mem id cfg.enabled_detectors) then [] else
    List.concat_map (function
      | S.IECFunction (_, p) -> analyze f true p.variables p.statements
      | S.IECFunctionBlock (_, p) -> analyze f false p.variables p.statements
      | S.IECProgram (_, p) -> analyze f false p.variables p.statements
      | _ -> []) i.elements
    |> List.sort (fun (a : Warn.t) (b : Warn.t) ->
        compare (a.linenr, a.column) (b.linenr, b.column))
  in
  { id; name; summary; check;
    doc_url = "https://github.com/GalvagniFederico/iec-checker/blob/master/SYSMAC.md#local-data-flow" }

let dead_store = detector "DeadStore" "Overwritten assignment"
    "Check scalar assignments overwritten on all paths before a read." overwrites

let read_before_write = detector "ReadBeforeWrite" "Read before local write"
    "Check first reads that can bypass an explicit scalar assignment." reads
