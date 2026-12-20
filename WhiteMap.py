#part1

import arcpy
import os

# --- Input parameters ---
input_gdb = arcpy.GetParameterAsText(0) # Input GDB
output_gdb = arcpy.GetParameterAsText(1) # Output GDB

# --- Set workspace and collect all feature classes ---
arcpy.env.workspace = input_gdb
all_features = []

# Feature classes in root
root_fcs = arcpy.ListFeatureClasses()
if root_fcs:
    for fc in root_fcs:
        all_features.append((fc, ""))

# Feature classes in datasets
datasets = arcpy.ListDatasets(feature_type="Feature")
if datasets:
    for ds in datasets:
        arcpy.env.workspace = os.path.join(input_gdb, ds)
        ds_fcs = arcpy.ListFeatureClasses()
        for fc in ds_fcs:
            all_features.append((fc, ds))

# --- Create Restriction Table ---
output_table = os.path.join(output_gdb, "RestrictionTable")
if arcpy.Exists(output_table):
    arcpy.management.Delete(output_table)

arcpy.management.CreateTable(output_gdb, "RestrictionTable")

# Add fields
fields = [
    ("LayerName", "TEXT"),
    ("DatasetName", "TEXT"),
    ("Restriction", "TEXT"),
    ("Buffer", "TEXT"),
    ("Distance", "DOUBLE"),
    ("CategoryField", "TEXT"),
    ("CategoryValues", "TEXT")
]
for field_name, field_type in fields:
    arcpy.management.AddField(output_table, field_name, field_type)

# --- Populate table with layer info ---
with arcpy.da.InsertCursor(output_table, [f[0] for f in fields]) as cursor:
    for fc_name, ds_name in all_features:
        cursor.insertRow([fc_name, ds_name, "", "", None, "", ""]) # Default empty or None

arcpy.AddMessage(f"Restriction table created successfully in: {output_table}")



#part2:

import arcpy
import os

# --- Parameters ---
input_gdb = arcpy.GetParameterAsText(0)
restriction_table = arcpy.GetParameterAsText(1)
study_area_path = arcpy.GetParameterAsText(2)
study_area_buffer_dist = arcpy.GetParameter(3)
whitemapping_result = arcpy.GetParameterAsText(4)

# --- Environment ---
arcpy.env.overwriteOutput = True
aprx = arcpy.mp.ArcGISProject("CURRENT")
default_gdb = aprx.defaultGeodatabase

# --- Repair study area geometry first ---
arcpy.management.RepairGeometry(study_area_path)

# --- Buffer study area if needed ---
if study_area_buffer_dist and float(study_area_buffer_dist) > 0:
    buffered_area = os.path.join(default_gdb, "Buffered_StudyArea")
    arcpy.management.Delete(buffered_area)
    arcpy.analysis.Buffer(study_area_path, buffered_area, f"{study_area_buffer_dist} Meters")
    study_area_for_processing = buffered_area
else:
    study_area_for_processing = study_area_path

# --- Read restriction table ---
required_fields = ["LayerName", "DatasetName", "Restriction", "Buffer", "Distance", "CategoryField", "CategoryValues"]
existing_fields = [f.name for f in arcpy.ListFields(restriction_table)]
missing_fields = [f for f in required_fields if f not in existing_fields]
if missing_fields:
    arcpy.AddError(f"Missing fields in Restriction Table: {', '.join(missing_fields)}")
    raise ValueError("Restriction Table missing required fields.")

restrictions_no_buffer = []
buffer_layers = []

with arcpy.da.SearchCursor(restriction_table, required_fields) as cursor:
    for row in cursor:
        layer_name, ds_name = row[0], row[1]
        is_restriction = (row[2] or "no").strip().lower()
        needs_buffer = (row[3] or "no").strip().lower()
        distance = row[4]
        cat_field = (row[5] or "").strip()
        cat_values = (row[6] or "").strip()

        # --- Only process if Restriction = yes ---
        if is_restriction not in ['yes', 'true', '1']:
            continue

        layer_path = os.path.join(input_gdb, ds_name, layer_name) if ds_name else os.path.join(input_gdb, layer_name)

        if not arcpy.Exists(layer_path):
            arcpy.AddWarning(f"Layer not found: {layer_path}")
            continue

        # --- Repair geometry before using the layer ---
        arcpy.management.RepairGeometry(layer_path)

        selected_layer = layer_path

        # --- Filter by category if provided ---
        if cat_field and cat_values:
            values = [f"'{v.strip()}'" for v in cat_values.split(",")]
            where_clause = f"{arcpy.AddFieldDelimiters(layer_path, cat_field)} IN ({','.join(values)})"

            arcpy.management.MakeFeatureLayer(layer_path, "tempLayer")
            arcpy.management.SelectLayerByAttribute("tempLayer", "NEW_SELECTION", where_clause)

            # If nothing is selected, skip this layer
            count_sel = int(arcpy.management.GetCount("tempLayer")[0])
            if count_sel == 0:
                arcpy.AddWarning(f"No matching categories for {layer_name} with {cat_field} = {cat_values}")
                continue

            selected_layer = os.path.join(default_gdb, f"Filtered_{layer_name}")
            arcpy.management.Delete(selected_layer)
            arcpy.management.CopyFeatures("tempLayer", selected_layer)

        # --- Clip to study area ---
        intersect_output = os.path.join(default_gdb, f"Intersect_{layer_name}")
        arcpy.management.Delete(intersect_output)
        arcpy.analysis.Intersect([selected_layer, study_area_for_processing], intersect_output)

        if int(arcpy.management.GetCount(intersect_output)[0]) == 0:
            continue

        # --- Apply buffer if required ---
        if needs_buffer in ['yes', 'true', '1'] and distance:
            dist_clean = str(distance).replace(".", "_") # make it safe for GDB names
            buffer_output = os.path.join(default_gdb, f"{layer_name}_Buffer_{dist_clean}m")
            arcpy.management.Delete(buffer_output)
            arcpy.analysis.Buffer(intersect_output, buffer_output, f"{distance} Meters")

            # --- Add BufferDist field with actual numeric value ---
            if "BufferDist" not in [f.name for f in arcpy.ListFields(buffer_output)]:
                arcpy.management.AddField(buffer_output, "BufferDist", "DOUBLE")

            with arcpy.da.UpdateCursor(buffer_output, ["BufferDist"]) as ucur:
                for row_buf in ucur:
                    row_buf[0] = float(distance)
                    ucur.updateRow(row_buf)

            buffer_layers.append(buffer_output)
        else:
            restrictions_no_buffer.append(intersect_output)
    

# --- STEP 1: Erase non-buffered restrictions ---
if restrictions_no_buffer:
    merged_no_buffer = os.path.join(default_gdb, "Merged_NoBuffer")
    arcpy.management.Delete(merged_no_buffer)
    arcpy.management.Merge(restrictions_no_buffer, merged_no_buffer)
    arcpy.management.RepairGeometry(merged_no_buffer)
    arcpy.management.RepairGeometry(study_area_for_processing)

    step1_result = os.path.join(default_gdb, "Step1_Erased")
    arcpy.management.Delete(step1_result)
    arcpy.analysis.Erase(study_area_for_processing, merged_no_buffer, step1_result)
else:
    step1_result = study_area_for_processing

# --- STEP 2: Erase buffered restrictions ---
final_net_area = os.path.join(default_gdb, "final_net_area")

if buffer_layers:
    merged_buffers = os.path.join(default_gdb, "Merged_Buffers")
    arcpy.management.Delete(merged_buffers)
    arcpy.management.Merge(buffer_layers, merged_buffers)
    arcpy.management.RepairGeometry(merged_buffers)
    arcpy.management.RepairGeometry(step1_result)

    arcpy.management.Delete(final_net_area)
    arcpy.analysis.Erase(step1_result, merged_buffers, final_net_area)
else:
    arcpy.management.Delete(final_net_area)
    arcpy.management.CopyFeatures(step1_result, final_net_area)

# --- Add result to map ---
map_obj = aprx.listMaps()[0]
map_obj.addDataFromPath(final_net_area)
arcpy.AddMessage("Processing complete. Final result written to 'final_net_area'.")
