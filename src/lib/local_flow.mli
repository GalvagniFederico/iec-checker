(** Opt-in, intraprocedural checks over structured ST statements. *)
val dead_store : Detector.t
val read_before_write : Detector.t
