from __future__ import annotations


def build_associations(message_id: str, entities: dict[str, list[str]]) -> list[tuple[str, str, str]]:
    source = f"message:{message_id}"
    associations: list[tuple[str, str, str]] = []

    for person in entities.get("people", []):
        associations.append((source, "mentions_person", f"person:{person}"))

    for project in entities.get("projects", []):
        associations.append((source, "relates_to_project", f"project:{project}"))

    for document in entities.get("documents", []):
        associations.append((source, "mentions_document", f"document:{document}"))

    for concept in entities.get("concepts", []):
        associations.append((source, "mentions_concept", f"concept:{concept}"))

    for person in entities.get("people", []):
        for project in entities.get("projects", []):
            associations.append((f"person:{person}", "connected_to_project", f"project:{project}"))

    for document in entities.get("documents", []):
        for person in entities.get("people", []):
            if person.casefold() in document.casefold():
                associations.append((f"document:{document}", "about_person", f"person:{person}"))
            else:
                associations.append((f"document:{document}", "involves_person", f"person:{person}"))
        for concept in entities.get("concepts", []):
            if concept.casefold() in document.casefold():
                associations.append((f"document:{document}", "about_concept", f"concept:{concept}"))

    return associations
