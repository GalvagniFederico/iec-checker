(* Sysmac NJ/NX, W501 section 6-3-7 and W502 SizeOfAry. *)
open Core
open IECCheckerCore
module S = Syntax
module AU = Ast_util

let id = "SysmacOpenArray"
let warn (ti : Tok_info.t) message = Warn.mk ti.linenr ti.col id message
let sizeofary name = String.Caseless.equal name "SizeOfAry"

let check_decl elem decl =
  match S.VarDecl.get_ty_spec decl with
  | Some (S.DTyDeclOpenArrayType (rank, _)) ->
    let ti = S.VarDecl.get_var_ti decl and name = S.VarDecl.get_var_name decl in
    (match elem with
     | S.IECFunction _ | S.IECFunctionBlock _ ->
       if rank > 3 then
         Some (warn ti (name ^ " exceeds the Sysmac limit of three array dimensions"))
       else None
     | _ -> Some (warn ti (name ^ " requires a VAR_IN_OUT parameter of a function or function block")))
  | _ -> None

(* A named input is represented by an assignment to the formal name. *)
let input_expr (arg : S.func_param_assign) =
  match arg.name, arg.stmt with
  | None, S.StmExpr (_, e) -> Some e
  | Some name, S.StmExpr (_, S.ExprBin (_, _, S.ASSIGN, e))
    when String.Caseless.equal name "In" -> Some e
  | _ -> None

let check_sizeofary lookup ti args =
  (* Only diagnose known scalars. A field, imported symbol or user-defined
     element type may itself be an array. Never infer its layout here. *)
  let scalar = function
    | S.ExprConstant _ -> true
    | S.ExprVariable (_, v) ->
      (match lookup v, S.VarUse.get_path v with
       | Some (S.DTyDeclSingleElement (S.DTySpecElementary _, _)), []
       | Some (S.DTyDeclSubrange _), []
       | Some (S.DTyDeclArrayType (_, S.TyElementary _, _)), [S.SymVar.Index _]
       | Some (S.DTyDeclOpenArrayType (_, S.TyElementary _)), [S.SymVar.Index _] -> true
       | _ -> false)
    | _ -> false
  in
  match List.find_map args ~f:input_expr with
  | None -> Some (warn ti "SizeOfAry requires an array input")
  | Some e when scalar e -> Some (warn ti "SizeOfAry requires a whole array as input")
  | Some _ -> None

let check_elem ~shadowed elem =
  let decls = AU.get_var_decls elem in
  let shadowed = shadowed || List.exists decls ~f:(fun d -> sizeofary (S.VarDecl.get_var_name d)) in
  let lookup v =
    List.find_map decls ~f:(fun d ->
      if String.equal (S.VarDecl.get_var_name d) (S.VarUse.get_name v)
      then S.VarDecl.get_ty_spec d else None)
  in
  let whole_open = function
    | S.ExprVariable (_, v) when List.is_empty (S.VarUse.get_path v) ->
      (match lookup v with Some (S.DTyDeclOpenArrayType _) -> true | _ -> false)
    | _ -> false
  in
  let exprs = AU.get_pou_subexprs elem in
  let calls =
    List.filter_map exprs ~f:(function S.ExprFuncCall (_, s) -> Some s | _ -> None)
    |> List.append (AU.get_pou_stmts elem)
    |> List.filter ~f:(function S.StmFuncCall _ -> true | _ -> false)
    |> List.dedup_and_sort ~compare:(fun a b -> Int.compare (S.stmt_get_id a) (S.stmt_get_id b))
  in
  let params = List.concat_map calls ~f:(function
      | S.StmFuncCall (_, _, args) ->
        List.filter_map args ~f:(fun (a : S.func_param_assign) ->
          match a.stmt with S.StmExpr (_, e) -> Some e | _ -> None)
      | _ -> []) in
  let assignments = List.filter_map exprs ~f:(function
      | S.ExprBin (ti, lhs, S.ASSIGN, rhs) as e
        when (whole_open lhs || whole_open rhs) && not (List.mem params e ~equal:phys_equal) ->
        Some (warn ti "Sysmac does not allow assigning a whole variable-length array")
      | _ -> None) in
  let sizes = List.filter_map calls ~f:(function
      | S.StmFuncCall (ti, f, args) when not shadowed && sizeofary (S.Function.get_name f) ->
        check_sizeofary lookup ti args
      | _ -> None) in
  List.filter_map decls ~f:(check_decl elem) @ assignments @ sizes

let check (i : Detector.inputs) =
  if not (Config.get ()).sysmac_arrays then []
  else
    let shadowed = List.exists i.elements ~f:(function
        | S.IECFunction (_, f) -> sizeofary (S.Function.get_name f.id)
        | _ -> false) in
    List.concat_map i.elements ~f:(check_elem ~shadowed)

let detector : Detector.t = {
  id;
  name = "Sysmac variable-length arrays and SizeOfAry";
  summary = "Check open array declarations, whole-array assignments and SizeOfAry inputs.";
  doc_url = "https://github.com/GalvagniFederico/iec-checker/blob/master/SYSMAC.md";
  check;
}
