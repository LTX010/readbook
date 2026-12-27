import type { Mentions, Relation, Span } from "../api";
import { MentionsView } from "./MentionsView";
import { RelationsView } from "./RelationsView";

type Props = {
  matches: Mentions;
  anchor: Span | null;
  preview: (span: Span) => void;
  more: () => void;
  loading: boolean;
  showRelations: boolean;
  relations: Relation[];
  notice: string;
};

export function ProfileCard({
  matches,
  anchor,
  preview,
  more,
  loading,
  showRelations,
  relations,
  notice,
}: Props) {
  return (
    <>
      <h3 className="term">{matches.term}</h3>
      {!showRelations && (
        <MentionsView
          matches={matches}
          anchor={anchor}
          preview={preview}
          more={more}
          loading={loading}
        />
      )}
      {showRelations && (
        <RelationsView
          relations={relations}
          preview={preview}
          notice={notice}
        />
      )}
    </>
  );
}
